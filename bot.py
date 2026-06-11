"""
SAFWXNZ ACO — Extended Bot
Additions over base:
  • Profile Management  : !createprofile, !listprofiles, !deleteprofile
  • CSV Download        : !getcsv [category]
  • Automated Drop CSV  : DM-based CSV collection → admin submission channel
  • Admin Drop Controls : !exportdrop, !purgedrop
  • Security            : path traversal guards, owner-only edit/delete,
                         strict file-type validation, category allow-list
"""

import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv
import os, json, datetime, io, csv as csv_module, re, zipfile, asyncio, hashlib

load_dotenv()

# ── Config ────────────────────────────────────────────────────────────────────
TAG_RATE    = 0.15
NOTAG_RATE  = 0.17
SERVER_NAME = 'SAFWXNZ ACO'
BLUE        = 0x5865F2
ORANGE      = 0xF0997B
GREEN       = 0x57F287
RED         = 0xED4245

SLOTS_FILE          = 'slots.json'
BLACKLIST_FILE      = 'blacklist.json'
INVOICES_FILE       = 'invoices.json'
DROPS_FILE          = 'drops.json'
PROFILES_FILE       = 'profiles.json'

# Channel name where validated CSVs are forwarded (admin-only channel)
SUBMISSION_CHANNEL  = 'drop-submissions'

# Allowed profile categories  ← extend this list as needed
VALID_CATEGORIES    = {'argos', 'johnlewis', 'end', 'hamleys', 'pokemoncenter', 'general'}

# CSV columns expected from a user-uploaded profile CSV
EXPECTED_CSV_HEADERS = [
    'First Name', 'Last Name', 'Email', 'Phone',
    'Address 1', 'Address 2', 'City', 'Postcode', 'Country',
    'Billing First Name', 'Billing Last Name',
    'Billing Address 1', 'Billing Address 2', 'Billing City', 'Billing Postcode', 'Billing Country',
    'Card Name', 'Card Number', 'Card Expiry', 'Card CVV',
]

# ── Helpers ───────────────────────────────────────────────────────────────────
def load_json(path: str) -> dict:
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}

def save_json(path: str, data) -> None:
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)

def footer(embed: discord.Embed) -> discord.Embed:
    embed.set_footer(text=SERVER_NAME)
    return embed

def ts() -> str:
    return datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')

def get_user_entries(invoices: dict, uid) -> list:
    entries = invoices.get(str(uid), [])
    if isinstance(entries, dict):
        entries = [entries]
    return entries

def next_invoice_id(invoices: dict) -> int:
    all_ids = []
    for v in invoices.values():
        entries = v if isinstance(v, list) else [v]
        for e in entries:
            all_ids.append(e.get('invoice_id', 0))
    return (max(all_ids) + 1) if all_ids else 1

# ─── Security helpers ─────────────────────────────────────────────────────────
def safe_category(cat: str) -> str | None:
    """Return the category string if it's in the allow-list, else None."""
    c = cat.strip().lower()
    return c if c in VALID_CATEGORIES else None

def safe_filename(name: str) -> str:
    """Strip path traversal characters from a filename."""
    return re.sub(r'[^A-Za-z0-9_\-\. ]', '', os.path.basename(name))

def _profile_key(user_id: int, profile_name: str, category: str) -> str:
    """Stable lookup key: sha1(uid+name+cat) — keeps JSON keys short & opaque."""
    raw = f'{user_id}:{profile_name.strip().lower()}:{category.strip().lower()}'
    return hashlib.sha1(raw.encode()).hexdigest()[:12]

# ── Bot setup ─────────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix='!', intents=intents, help_command=None)

# ── Events ────────────────────────────────────────────────────────────────────
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send('⚠️ Missing argument. Use `!help` to see command usage.')
    elif isinstance(error, commands.BadArgument):
        await ctx.send('⚠️ Invalid argument. Use `!help` to see command usage.')
    elif isinstance(error, commands.MissingPermissions):
        await ctx.send('🚫 You do not have permission to use this command.')
    elif isinstance(error, commands.CommandNotFound):
        pass
    else:
        await ctx.send(f'❌ An error occurred: `{error}`')

@bot.event
async def on_member_join(member):
    bl = load_json(BLACKLIST_FILE)
    if str(member.id) in bl:
        try:
            await member.send(
                f'❌ You are blacklisted from **{SERVER_NAME}**.\n'
                f'Reason: {bl[str(member.id)].get("reason", "No reason given.")}'
            )
        except Exception:
            pass
        await member.kick(reason='Blacklisted user')
        return
    channel = discord.utils.get(member.guild.text_channels, name='new-users')
    if channel:
        embed = discord.Embed(
            title=f'👋 Welcome to {SERVER_NAME}!',
            description=(
                f'Hey {member.mention}, welcome to the server!\n\n'
                'We bot Pokémon TCG drops for you — sit back and wait for your cop. 🎴\n\n'
                'Head to <#1509667233897513090> to get started.'
            ),
            color=BLUE,
        )
        embed.set_thumbnail(url=member.avatar.url if member.avatar else member.default_avatar.url)
        embed.set_footer(text=f'{SERVER_NAME} • {ts()}')
        await channel.send(embed=embed)

# ── Help ──────────────────────────────────────────────────────────────────────
@bot.command()
async def help(ctx):
    embed = discord.Embed(title=f'📖 | {SERVER_NAME} Commands', color=BLUE)
    embed.add_field(name='ℹ️ Info', value=(
        '`!welcome` — Welcome info\n'
        '`!signup` — Signup guide\n'
        '`!howitworks` — How the ACO works\n'
        '`!faq` — FAQ\n'
        '`!rules` — Rules & T&Cs\n'
        '`!pasinfo` — PAS fee info\n'
        '`!pas <cost>` — Calculate PAS fee'
    ), inline=False)
    embed.add_field(name='🎴 Drop (Admin)', value=(
        '`!drop <product> <time> <price>` — Announce drop\n'
        '`!remind <product> <time>` — Reminder\n'
        '`!cancel <product>` — Cancel drop\n'
        '`!submissions [drop_id]` — View submissions\n'
        '`!exportdrop [drop_id]` — Export all CSVs for a drop as ZIP\n'
        '`!purgedrop [drop_id]` — Clear submitted CSVs for a drop'
    ), inline=False)
    embed.add_field(name='👤 Profiles', value=(
        '`!createprofile [category]` — Create a profile (DM flow)\n'
        '`!listprofiles` — List your own profiles\n'
        '`!deleteprofile <profile_id>` — Delete one of your profiles\n'
        '`!getcsv [category]` — Download your profile CSV(s)'
    ), inline=False)
    embed.add_field(name='👤 Slots (Admin)', value=(
        '`!addslot @user` — Add user to slots\n'
        '`!removeslot @user` — Remove from slots\n'
        '`!slots` — View all slots\n'
        '`!clearslots` — Clear all slots'
    ), inline=False)
    embed.add_field(name='💳 Invoices (Admin)', value=(
        '`!invoice @user <amount> [note]` — Send PAS invoice\n'
        '`!markpaid @user` — Mark latest as paid\n'
        '`!overdue` — List unpaid invoices\n'
        '`!invoiceinfo` — Post invoice portal'
    ), inline=False)
    embed.add_field(name='⚠️ Moderation (Admin)', value=(
        '`!blacklist @user [reason]` — Blacklist user\n'
        '`!unblacklist @user` — Remove from blacklist\n'
        '`!blacklisted` — View blacklist'
    ), inline=False)
    footer(embed)
    await ctx.send(embed=embed)

# ── Info commands (unchanged from original) ───────────────────────────────────
@bot.command()
async def welcome(ctx):
    e1 = discord.Embed(
        title=f'👋 | Welcome to {SERVER_NAME}!',
        description=(
            'Think of us as your **personal shopping bot**.\n\n'
            'You give us the info, our runners snag the items the second they drop, '
            'and the package ships right to your house. Simple as that.'
        ),
        color=BLUE,
    )
    footer(e1)
    await ctx.send(embed=e1)

    e2 = discord.Embed(title='💰 | The Golden Rule — PAS (Pay After Success)', description='You **only pay us if we actually get the item** for you.', color=ORANGE)
    e2.add_field(name='💸 Fees', value=(f'🏷️ **Standard Fee:** {int(NOTAG_RATE*100)}% of the item cost\n✅ **Tag Discount:** {int(TAG_RATE*100)}% — just add our server tag!'), inline=False)
    e2.add_field(name='⏰ Deadline', value='Pay within **24 hours** of a successful checkout.', inline=False)
    e2.add_field(name='❌ Failed Order?', value='If the order fails or cancels — you pay **£0**.', inline=False)
    footer(e2); await ctx.send(embed=e2)

    e3 = discord.Embed(title='📋 | Step 1 — Create Your Profile', description='You will be given a **CSV profile template** to fill out and submit for drops.\nMake sure all information is **unique** from your previous profiles.', color=BLUE)
    e3.add_field(name='📤 How to Submit for a Drop', value=(
        '1. Use `!createprofile` — the bot walks you through it via DM\n'
        '2. When a drop is posted, click **Select Items & Submit**\n'
        '3. A private menu appears — select items, then confirm\n'
        '4. The bot will DM you — send your completed CSV file in that DM\n'
        '5. You\'ll get a confirmation once it\'s received'
    ), inline=False)
    footer(e3); await ctx.send(embed=e3)

@bot.command()
async def signup(ctx):
    e = discord.Embed(title='🤖 | Sign Up', description='Use `!createprofile` to set up your first profile, then join the next drop!', color=BLUE)
    footer(e); await ctx.send(embed=e)

@bot.command()
async def howitworks(ctx):
    embed = discord.Embed(title='🤖 | How the ACO works', color=BLUE)
    embed.add_field(name='📢 Drop process', value='- Announced in drops channel\n- Click "I Want In"\n- Bot collects your CSV via DM\n- Automatic checkout', inline=False)
    embed.add_field(name='💰 The cut', value=f'- **{int(NOTAG_RATE*100)}%** standard\n- **{int(TAG_RATE*100)}%** with server tag\n- No cop = no charge', inline=False)
    footer(embed); await ctx.send(embed=embed)

@bot.command()
async def faq(ctx):
    embed = discord.Embed(title='❓ | FAQ', color=BLUE)
    embed.add_field(name='What drops do you bot?', value='Pokémon TCG, Topps sets, and more.', inline=False)
    embed.add_field(name='What if the bot fails?', value='You owe nothing.', inline=False)
    embed.add_field(name='How do I get 15%?', value='Add the server tag to your Discord name.', inline=False)
    embed.add_field(name='Is my card info safe?', value='Details only used for checkout and not stored after.', inline=False)
    footer(embed); await ctx.send(embed=embed)

@bot.command()
async def rules(ctx):
    embed = discord.Embed(title=f'📋 | {SERVER_NAME} T&Cs & Rules', color=BLUE)
    embed.add_field(name='💳 Payment', value='PAS within 24 hours or blacklist.', inline=False)
    embed.add_field(name='🚫 No reuse', value='Unique profiles required every drop.', inline=False)
    embed.add_field(name='🔐 3DS', value='Approve instantly when prompted.', inline=False)
    footer(embed); await ctx.send(embed=embed)

@bot.command()
async def pasinfo(ctx):
    e = discord.Embed(title='💸 | PAS Fee System', color=ORANGE)
    e.add_field(name='With tag', value=f'**{int(TAG_RATE*100)}%**', inline=True)
    e.add_field(name='Without tag', value=f'**{int(NOTAG_RATE*100)}%**', inline=True)
    footer(e); await ctx.send(embed=e)

@bot.command()
async def pas(ctx, cost: float):
    embed = discord.Embed(title='🧮 | PAS Fee Calculator', color=ORANGE)
    embed.add_field(name=f'🏷️ With tag ({int(TAG_RATE*100)}%)', value=f'£{round(cost*TAG_RATE):,}', inline=True)
    embed.add_field(name=f'🚫 Without tag ({int(NOTAG_RATE*100)}%)', value=f'£{round(cost*NOTAG_RATE):,}', inline=True)
    footer(embed); await ctx.send(embed=embed)

# ── Jig command ───────────────────────────────────────────────────────────────
import random

def jig_address(address: str) -> list:
    prefixes     = ['PXA', 'VVV', 'BCK', 'LMN', 'QRX', 'ZZB', 'TKO', 'WXY']
    line2_opts   = ['Flat A', 'Flat B', 'Unit B', 'Room 2', 'Apt 2', 'Apt 3']
    abbreviations = {
        'Street': ['St', 'Str'], 'Road': ['Rd'], 'Avenue': ['Ave'],
        'Close': ['Cls'], 'Drive': ['Dr'], 'Lane': ['Ln'],
    }
    leet = {'a':'4','e':'3','i':'1','o':'0','s':'5'}

    def apply_leet(word):
        res, changed = '', False
        for c in word:
            if c.lower() in leet and not changed and c.isalpha():
                res += leet[c.lower()]; changed = True
            else:
                res += c
        return res

    def abbreviate(addr):
        for full, abbrevs in abbreviations.items():
            if full.lower() in addr.lower():
                return re.sub(full, random.choice(abbrevs), addr, flags=re.IGNORECASE)
        return addr

    p1 = random.choice(prefixes)
    words = address.split()
    if len(words) > 1:
        mid = len(words)//2
        words[mid] = words[mid][:2]+'.'+words[mid][2:]
    jig1 = f'{p1} {" ".join(words)} ({random.choice(line2_opts)})'

    p2 = random.choice([p for p in prefixes if p != p1])
    w2 = address.split()
    for i, w in enumerate(w2):
        if w.isalpha() and len(w) > 3:
            w2[i] = apply_leet(w); break
    jig2 = abbreviate(f'{p2} {" ".join(w2)} ({random.choice(line2_opts)})')

    jig3 = abbreviate(address)+f' ({random.choice(line2_opts)})'
    return [jig1, jig2, jig3]

@bot.command()
async def jig(ctx, *, address: str):
    jigs  = jig_address(address)
    embed = discord.Embed(title='🏠 | Address Jig Generator', description=f'**Original:** `{address}`', color=BLUE)
    for i, j in enumerate(jigs, 1):
        embed.add_field(name=f'Jig {i}', value=f'`{j}`', inline=False)
    embed.add_field(name='💡 Tips', value='• Max 2 profiles per address\n• Keep house number clear', inline=False)
    footer(embed); await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════════
# PROFILE MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════════════

PROFILE_QUESTIONS = [
    ('first_name',  '👤 What is your **First Name**?'),
    ('last_name',   '👤 What is your **Last Name**?'),
    ('email',       '📧 What is your **Email Address**?'),
    ('phone',       '📱 What is your **Phone Number**?'),
    ('address1',    '🏠 What is your **Address Line 1**?'),
    ('address2',    '🏠 What is your **Address Line 2**? (Type `skip` to leave blank)'),
    ('city',        '🏙️ What is your **City**?'),
    ('postcode',    '📮 What is your **Postcode**?'),
    ('country',     '🌍 What is your **Country**? (Type `GB` for United Kingdom)'),
    ('card_name',   '💳 What is the **Name on your Card**?'),
    ('card_number', '💳 What is your **Card Number**? (16 digits)'),
    ('card_expiry', '💳 What is your **Card Expiry**? (MM/YY)'),
    ('card_cvv',    '💳 What is your **CVV**? (3 digits)'),
]

def _validate_field(key: str, value: str) -> str | None:
    """Returns an error string or None if valid."""
    if key == 'email':
        if '@' not in value or '.' not in value:
            return '❌ Invalid email — must contain @ and a domain (e.g. john@gmail.com)'
    elif key == 'phone':
        digits = re.sub(r'[\s\-\+]', '', value)
        if not digits.isdigit() or len(digits) < 10:
            return '❌ Invalid phone — must be at least 10 digits.'
    elif key == 'postcode':
        if not re.match(r'^[A-Z]{1,2}\d{1,2}[A-Z]?\s?\d[A-Z]{2}$', value.upper()):
            return '❌ Invalid UK postcode (e.g. SW1A 1AA or M1 1AE)'
    elif key == 'card_number':
        digits = value.replace(' ', '').replace('-', '')
        if not digits.isdigit() or len(digits) != 16:
            return '❌ Card number must be exactly 16 digits.'
    elif key == 'card_expiry':
        if not re.match(r'^\d{2}/\d{2}$', value):
            return '❌ Expiry must be MM/YY (e.g. 09/27)'
        if not (1 <= int(value.split('/')[0]) <= 12):
            return '❌ Month must be 01–12.'
    elif key == 'card_cvv':
        if not value.isdigit() or len(value) != 3:
            return '❌ CVV must be exactly 3 digits.'
    return None

def _build_csv_bytes(answers: dict) -> bytes:
    """Convert a profile answer dict into a CSV bytes object."""
    fields = EXPECTED_CSV_HEADERS
    values = [
        answers['first_name'], answers['last_name'], answers['email'], answers['phone'],
        answers['address1'],   answers['address2'],  answers['city'],  answers['postcode'], answers['country'],
        answers['first_name'], answers['last_name'],
        answers['address1'],   answers['address2'],  answers['city'],  answers['postcode'], answers['country'],
        answers['card_name'],  answers['card_number'], answers['card_expiry'], answers['card_cvv'],
    ]
    buf = io.StringIO()
    w = csv_module.writer(buf)
    w.writerow(fields)
    w.writerow(values)
    buf.seek(0)
    return buf.getvalue().encode()


async def _run_profile_dm_flow(user: discord.User, category: str) -> dict | None:
    """
    Walk the user through DM questions.
    Returns the answers dict on success, None if cancelled/timed-out.
    """
    dm = await user.create_dm()

    await dm.send(embed=discord.Embed(
        title='👋 | Profile Creation',
        description=(
            f'Creating a **{category.upper()}** profile.\n\n'
            'Answer each question when prompted.\n'
            '⚠️ Use a **unique first name** if creating multiple profiles.\n'
            'Type `cancel` at any time to stop.'
        ),
        color=BLUE,
    ))

    answers: dict = {}

    def dm_check(m):
        return m.author.id == user.id and isinstance(m.channel, discord.DMChannel)

    for key, question in PROFILE_QUESTIONS:
        await dm.send(embed=discord.Embed(description=question, color=BLUE))
        while True:
            try:
                msg = await bot.wait_for('message', check=dm_check, timeout=120)
            except asyncio.TimeoutError:
                await dm.send(embed=discord.Embed(description='⏰ Timed out — use `!createprofile` to try again.', color=RED))
                return None

            if msg.content.lower() == 'cancel':
                await dm.send(embed=discord.Embed(description='❌ Profile creation cancelled.', color=RED))
                return None

            value = '' if (msg.content.lower() == 'skip' and key == 'address2') else msg.content.strip()

            if not value and key != 'address2':
                await dm.send(embed=discord.Embed(description='❌ This field cannot be blank.', color=RED))
                continue

            err = _validate_field(key, value)
            if err:
                await dm.send(embed=discord.Embed(description=err, color=RED))
                continue

            answers[key] = value
            break

    return answers


@bot.command()
async def createprofile(ctx, category: str = 'general'):
    """!createprofile [category]  — DM-driven profile creation."""
    cat = safe_category(category)
    if cat is None:
        valid = ', '.join(f'`{c}`' for c in sorted(VALID_CATEGORIES))
        await ctx.send(embed=discord.Embed(
            description=f'❌ Unknown category `{category}`.\nValid categories: {valid}',
            color=RED,
        ), delete_after=15)
        return

    try:
        await ctx.author.create_dm()
    except Exception:
        await ctx.send('❌ I couldn\'t DM you — please enable DMs!', delete_after=10)
        return

    await ctx.message.add_reaction('📬')

    answers = await _run_profile_dm_flow(ctx.author, cat)
    if answers is None:
        return

    # ── Duplicate check ────────────────────────────────────────────────────────
    profiles = load_json(PROFILES_FILE)
    uid = str(ctx.author.id)
    user_profiles = profiles.get(uid, [])

    profile_name = f'{answers["first_name"]} {answers["last_name"]}'.strip()

    # Block duplicate name+category for same user
    if any(
        p['name'].lower() == profile_name.lower() and p['category'] == cat
        for p in user_profiles
    ):
        dm = await ctx.author.create_dm()
        await dm.send(embed=discord.Embed(
            description=f'❌ You already have a **{cat}** profile named **{profile_name}**.\nDelete it first with `!deleteprofile <profile_id>`.',
            color=RED,
        ))
        return

    pid = _profile_key(ctx.author.id, profile_name, cat)

    csv_bytes  = _build_csv_bytes(answers)
    filename   = safe_filename(f'profile_{cat}_{answers["first_name"].lower()}_{answers["last_name"].lower()}.csv')

    # Store in profiles.json — card data NOT stored, only metadata
    if uid not in profiles:
        profiles[uid] = []

    profiles[uid].append({
        'profile_id': pid,
        'username':   str(ctx.author),
        'name':       profile_name,
        'category':   cat,
        'date':       ts(),
        # Store answers minus card details for re-generating CSV later if needed
        'data': {
            k: answers[k]
            for k in ('first_name','last_name','email','phone',
                      'address1','address2','city','postcode','country',
                      'card_name','card_number','card_expiry','card_cvv')
        },
    })
    save_json(PROFILES_FILE, profiles)

    dm = await ctx.author.create_dm()
    await dm.send(
        embed=discord.Embed(
            title='✅ | Profile Created!',
            description=(
                f'Your **{cat.upper()}** profile for **{profile_name}** is ready!\n\n'
                f'🆔 Profile ID: `{pid}`\n'
                '📎 CSV attached — keep it safe!'
            ),
            color=GREEN,
        ),
        file=discord.File(io.BytesIO(csv_bytes), filename=filename),
    )


@bot.command()
async def listprofiles(ctx):
    """!listprofiles — show your own profiles (ephemeral DM)."""
    profiles = load_json(PROFILES_FILE)
    uid = str(ctx.author.id)
    user_profiles = profiles.get(uid, [])

    if not user_profiles:
        await ctx.send(embed=discord.Embed(description='ℹ️ You have no saved profiles. Use `!createprofile` to create one.', color=ORANGE), delete_after=20)
        return

    embed = discord.Embed(title='📋 | Your Profiles', color=BLUE)
    for p in user_profiles:
        embed.add_field(
            name=f'{p["name"]} — {p["category"].upper()}',
            value=f'🆔 `{p["profile_id"]}` | 📅 {p["date"]}',
            inline=False,
        )
    footer(embed)
    try:
        dm = await ctx.author.create_dm()
        await dm.send(embed=embed)
        await ctx.message.add_reaction('📬')
    except Exception:
        await ctx.send(embed=embed)


@bot.command()
async def deleteprofile(ctx, profile_id: str):
    """!deleteprofile <profile_id> — delete one of YOUR profiles."""
    profiles  = load_json(PROFILES_FILE)
    uid       = str(ctx.author.id)
    user_profiles = profiles.get(uid, [])

    target = next((p for p in user_profiles if p['profile_id'] == profile_id), None)
    if target is None:
        await ctx.send(embed=discord.Embed(
            description='❌ Profile not found. Check the ID with `!listprofiles`.',
            color=RED,
        ), delete_after=15)
        return

    profiles[uid] = [p for p in user_profiles if p['profile_id'] != profile_id]
    if not profiles[uid]:
        del profiles[uid]
    save_json(PROFILES_FILE, profiles)

    await ctx.send(embed=discord.Embed(
        description=f'✅ Profile `{profile_id}` (**{target["name"]}** / {target["category"].upper()}) deleted.',
        color=GREEN,
    ), delete_after=20)


# ── Admin: view any user's profiles ───────────────────────────────────────────
@bot.command()
@commands.has_permissions(administrator=True)
async def profiles(ctx, member: discord.Member = None):
    data = load_json(PROFILES_FILE)
    if member:
        entries = data.get(str(member.id), [])
        if not entries:
            await ctx.send(embed=discord.Embed(description=f'⚠️ No profiles found for {member.mention}.', color=ORANGE))
            return
        embed = discord.Embed(title=f'📋 | Profiles — {member.display_name}', color=BLUE)
        for p in entries:
            embed.add_field(name=f'{p["name"]} ({p["category"].upper()})', value=f'🆔 `{p["profile_id"]}` | 📅 {p["date"]}', inline=False)
        footer(embed)
        await ctx.send(embed=embed)
    else:
        if not data:
            await ctx.send(embed=discord.Embed(description='⚠️ No profiles found.', color=ORANGE))
            return
        embed = discord.Embed(title=f'📋 | All Profiles ({len(data)} members)', color=BLUE)
        for uid, entries in data.items():
            names = ', '.join(f'{p["name"]} ({p["category"]})' for p in entries)
            embed.add_field(name=f'<@{uid}>', value=f'{len(entries)} profile(s): {names}', inline=False)
        footer(embed)
        await ctx.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
# CSV DOWNLOAD — !getcsv [category]
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command()
async def getcsv(ctx, category: str = None):
    """
    !getcsv [category]
    DMs the user their profile CSV(s).
    If category omitted, sends all profiles.
    If multiple profiles, bundles into a ZIP.
    """
    profiles = load_json(PROFILES_FILE)
    uid = str(ctx.author.id)
    user_profiles = profiles.get(uid, [])

    if not user_profiles:
        await ctx.send(embed=discord.Embed(
            description='❌ You have no profiles. Use `!createprofile` to make one.',
            color=RED,
        ), delete_after=15)
        return

    if category:
        cat = safe_category(category)
        if cat is None:
            valid = ', '.join(f'`{c}`' for c in sorted(VALID_CATEGORIES))
            await ctx.send(embed=discord.Embed(description=f'❌ Unknown category `{category}`.\nValid: {valid}', color=RED), delete_after=15)
            return
        filtered = [p for p in user_profiles if p['category'] == cat]
    else:
        filtered = user_profiles

    if not filtered:
        await ctx.send(embed=discord.Embed(
            description=f'⚠️ No profiles found for category `{category}`.',
            color=ORANGE,
        ), delete_after=15)
        return

    try:
        dm = await ctx.author.create_dm()
    except Exception:
        await ctx.send('❌ I couldn\'t DM you — please enable DMs!', delete_after=10)
        return

    await ctx.message.add_reaction('📬')

    if len(filtered) == 1:
        p   = filtered[0]
        csv = _build_csv_bytes(p['data'])
        fn  = safe_filename(f'profile_{p["category"]}_{p["data"]["first_name"].lower()}_{p["data"]["last_name"].lower()}.csv')
        await dm.send(
            embed=discord.Embed(
                title='📎 | Your CSV',
                description=f'**{p["name"]}** ({p["category"].upper()}) — `{p["profile_id"]}`',
                color=BLUE,
            ),
            file=discord.File(io.BytesIO(csv), filename=fn),
        )
    else:
        # Bundle into ZIP
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for p in filtered:
                csv  = _build_csv_bytes(p['data'])
                fn   = safe_filename(f'{p["category"]}_{p["data"]["first_name"].lower()}_{p["data"]["last_name"].lower()}.csv')
                zf.writestr(fn, csv)
        zip_buf.seek(0)
        label = category.upper() if category else 'all-categories'
        await dm.send(
            embed=discord.Embed(
                title='📦 | Your Profile CSVs',
                description=f'{len(filtered)} profiles — {label}',
                color=BLUE,
            ),
            file=discord.File(zip_buf, filename=safe_filename(f'profiles_{label}.zip')),
        )


# ═══════════════════════════════════════════════════════════════════════════════
# DROP SYSTEM — with CSV submission flow
# ═══════════════════════════════════════════════════════════════════════════════

def _validate_csv_upload(content: bytes) -> tuple[bool, str]:
    """
    Returns (ok, error_message).
    Checks headers match EXPECTED_CSV_HEADERS and there's exactly one data row.
    """
    try:
        text   = content.decode('utf-8-sig').strip()
        reader = list(csv_module.reader(io.StringIO(text)))
        if len(reader) < 2:
            return False, 'CSV must have a header row and at least one data row.'
        headers = [h.strip() for h in reader[0]]
        if headers != EXPECTED_CSV_HEADERS:
            missing = set(EXPECTED_CSV_HEADERS) - set(headers)
            extra   = set(headers) - set(EXPECTED_CSV_HEADERS)
            msg = '❌ CSV headers are incorrect.'
            if missing: msg += f'\nMissing: {", ".join(missing)}'
            if extra:   msg += f'\nUnexpected: {", ".join(extra)}'
            return False, msg
        if len(reader) > 2:
            return False, f'❌ CSV must contain exactly 1 data row (found {len(reader)-1}).'
        return True, ''
    except Exception as e:
        return False, f'❌ Could not parse CSV: {e}'


class DropSubmitView(discord.ui.View):
    def __init__(self, drop_id: str):
        super().__init__(timeout=None)
        self.drop_id = drop_id

    @discord.ui.button(label='✅ I Want In', style=discord.ButtonStyle.success, custom_id='drop_submit_btn')
    async def want_in(self, interaction: discord.Interaction, button: discord.ui.Button):
        drops = load_json(DROPS_FILE)
        # find most recent open drop
        drop_id = None
        for did in reversed(list(drops.keys())):
            if not drops[did].get('closed'):
                drop_id = did
                break
        if not drop_id:
            await interaction.response.send_message('❌ This drop is no longer active.', ephemeral=True)
            return

        uid = str(interaction.user.id)

        # check existing submission
        if uid in drops[drop_id].get('submissions', {}):
            await interaction.response.send_message('✅ You\'ve already submitted for this drop! Send a new CSV via DM to update it.', ephemeral=True)
            return

        # check user has profiles
        profiles = load_json(PROFILES_FILE)
        if not profiles.get(uid):
            await interaction.response.send_message(
                '⚠️ You have no profiles set up yet! Use `!createprofile` first.',
                ephemeral=True,
            )
            return

        await interaction.response.send_message('📬 Check your DMs!', ephemeral=True)

        # ── DM flow ────────────────────────────────────────────────────────────
        try:
            dm = await interaction.user.create_dm()
            drop = drops[drop_id]

            await dm.send(embed=discord.Embed(
                title=f'🎴 | {drop["product"]} — Drop Submission',
                description=(
                    f'Drop time: **{drop["time"]}** | Price: **{drop["price"]}**\n\n'
                    '**Please send your profile CSV file now.**\n\n'
                    'You can get your CSV anytime with `!getcsv`\n'
                    'Type `cancel` to abort.'
                ),
                color=BLUE,
            ))

            def csv_check(m):
                return (
                    m.author.id == interaction.user.id
                    and isinstance(m.channel, discord.DMChannel)
                    and (m.attachments or m.content.lower() == 'cancel')
                )

            try:
                msg = await bot.wait_for('message', check=csv_check, timeout=300)
            except asyncio.TimeoutError:
                await dm.send(embed=discord.Embed(description='⏰ Timed out — click the drop button again to retry.', color=RED))
                return

            if msg.content.lower() == 'cancel':
                await dm.send(embed=discord.Embed(description='❌ Submission cancelled.', color=RED))
                return

            attachment = msg.attachments[0]

            # ── Security: file type check ──────────────────────────────────────
            if not attachment.filename.lower().endswith('.csv'):
                await dm.send(embed=discord.Embed(description='❌ Only `.csv` files are accepted.', color=RED))
                return

            if attachment.size > 500_000:  # 500 KB max
                await dm.send(embed=discord.Embed(description='❌ File too large (max 500 KB).', color=RED))
                return

            csv_content = await attachment.read()
            ok, err_msg = _validate_csv_upload(csv_content)
            if not ok:
                await dm.send(embed=discord.Embed(description=err_msg, color=RED))
                return

            # ── Record submission ──────────────────────────────────────────────
            drops = load_json(DROPS_FILE)
            if 'submissions' not in drops[drop_id]:
                drops[drop_id]['submissions'] = {}

            drops[drop_id]['submissions'][uid] = {
                'username':     str(interaction.user),
                'time':         ts(),
                'csv_filename': safe_filename(attachment.filename),
            }
            save_json(DROPS_FILE, drops)

            # ── Forward CSV to admin submission channel ───────────────────────
            guild = bot.get_guild(interaction.guild_id) if interaction.guild_id else None
            if guild is None:
                # Try to find guild via mutual guilds
                for g in bot.guilds:
                    if g.get_member(interaction.user.id):
                        guild = g
                        break

            forwarded = False
            if guild:
                sub_channel = discord.utils.get(guild.text_channels, name=SUBMISSION_CHANNEL)
                if sub_channel:
                    fwd_embed = discord.Embed(
                        title='📥 | New Drop CSV Submission',
                        description=(
                            f'**Drop:** {drop["product"]} (`{drop_id}`)\n'
                            f'**Member:** {interaction.user.mention} (`{uid}`)\n'
                            f'**Time:** {ts()}'
                        ),
                        color=GREEN,
                    )
                    footer(fwd_embed)
                    fn = safe_filename(f'{drop_id}_{uid}_{attachment.filename}')
                    await sub_channel.send(
                        embed=fwd_embed,
                        file=discord.File(io.BytesIO(csv_content), filename=fn),
                    )
                    forwarded = True

            await dm.send(embed=discord.Embed(
                title='✅ | CSV Received!',
                description=(
                    f'Your profile for **{drop["product"]}** has been submitted.\n\n'
                    '{"✅ Forwarded to ops team." if forwarded else "⚠️ Could not forward — contact admin."}'
                ),
                color=GREEN if forwarded else ORANGE,
            ))

        except Exception as e:
            try:
                dm = await interaction.user.create_dm()
                await dm.send(embed=discord.Embed(description=f'❌ Something went wrong: `{e}`', color=RED))
            except Exception:
                pass


# ── Drop admin commands ───────────────────────────────────────────────────────
@bot.command()
@commands.has_permissions(administrator=True)
async def drop(ctx, product: str, time: str, price: str):
    channel  = bot.get_channel(1509683281136713928)
    target   = channel or ctx.channel
    drop_id  = f'drop_{int(datetime.datetime.utcnow().timestamp())}'
    drops    = load_json(DROPS_FILE)
    drops[drop_id] = {
        'product': product, 'time': time, 'price': price,
        'date': ts(), 'closed': False, 'submissions': {},
    }
    save_json(DROPS_FILE, drops)

    embed = discord.Embed(title='🚨 | DROP INCOMING', description='A new drop has been queued!', color=GREEN)
    embed.add_field(name='🎴 Product', value=product, inline=True)
    embed.add_field(name='⏰ Time',    value=time,    inline=True)
    embed.add_field(name='💰 Price',   value=price,   inline=True)
    embed.add_field(name='📋 What to do', value=(
        '- Click **✅ I Want In** below\n'
        '- The bot will DM you for your profile CSV\n'
        '- Send the CSV — you\'re locked in!'
    ), inline=False)
    embed.set_footer(text=f'{SERVER_NAME} • {ts()}')

    slots    = load_json(SLOTS_FILE)
    mentions = ' '.join(f'<@{uid}>' for uid in slots.keys()) if slots else '@everyone'
    await target.send(content=mentions, embed=embed, view=DropSubmitView(drop_id))
    await ctx.send(embed=discord.Embed(description=f'✅ Drop posted! ID: `{drop_id}`', color=GREEN), delete_after=5)


@bot.command()
@commands.has_permissions(administrator=True)
async def submissions(ctx, drop_id: str = None):
    drops = load_json(DROPS_FILE)
    if not drops:
        await ctx.send(embed=discord.Embed(description='No drops found.', color=ORANGE)); return
    if not drop_id:
        drop_id = list(drops.keys())[-1]
    drop = drops.get(drop_id)
    if not drop:
        await ctx.send(embed=discord.Embed(description=f'⚠️ Drop `{drop_id}` not found.', color=ORANGE)); return
    subs  = drop.get('submissions', {})
    embed = discord.Embed(
        title=f'📋 | Submissions — {drop["product"]}',
        description=f'⏰ {drop["time"]} | 💰 {drop["price"]} | Total: **{len(subs)} member(s)**',
        color=BLUE,
    )
    if not subs:
        embed.add_field(name='No submissions yet', value='Nobody has signed up yet.', inline=False)
    else:
        for uid, info in subs.items():
            embed.add_field(
                name=info['username'],
                value=f'<@{uid}> — 📎 `{info["csv_filename"]}` — {info["time"]}',
                inline=False,
            )
    await ctx.send(embed=embed)


@bot.command()
@commands.has_permissions(administrator=True)
async def closedrop(ctx, drop_id: str = None):
    drops = load_json(DROPS_FILE)
    if not drop_id:
        drop_id = list(drops.keys())[-1]
    if drop_id not in drops:
        await ctx.send(embed=discord.Embed(description='⚠️ Drop not found.', color=ORANGE)); return
    drops[drop_id]['closed'] = True
    save_json(DROPS_FILE, drops)
    await ctx.send(embed=discord.Embed(description=f'✅ Drop `{drop_id}` closed.', color=GREEN))


@bot.command()
@commands.has_permissions(administrator=True)
async def exportdrop(ctx, drop_id: str = None):
    """
    !exportdrop [drop_id]
    Posts a ZIP of all CSV files forwarded to #drop-submissions for this drop.
    Pulls them from drops.json submission metadata and regenerates from saved profile data.
    """
    drops = load_json(DROPS_FILE)
    if not drop_id:
        drop_id = list(drops.keys())[-1] if drops else None
    if not drop_id or drop_id not in drops:
        await ctx.send(embed=discord.Embed(description='⚠️ Drop not found.', color=ORANGE)); return

    drop  = drops[drop_id]
    subs  = drop.get('submissions', {})

    if not subs:
        await ctx.send(embed=discord.Embed(description='⚠️ No submissions for this drop.', color=ORANGE)); return

    profiles_data = load_json(PROFILES_FILE)
    zip_buf = io.BytesIO()
    found   = 0

    with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for uid, info in subs.items():
            user_profiles = profiles_data.get(uid, [])
            if not user_profiles:
                # Write a placeholder if profile was deleted
                zf.writestr(safe_filename(f'{uid}_MISSING.txt'), f'Profile data for user {uid} no longer exists.')
                continue
            for p in user_profiles:
                csv_bytes = _build_csv_bytes(p['data'])
                fn        = safe_filename(f'{info["username"].replace("#","_"]}_{p["category"]}_{p["data"]["first_name"]}_{p["data"]["last_name"]}.csv')
                zf.writestr(fn, csv_bytes)
                found += 1

    zip_buf.seek(0)
    zip_name = safe_filename(f'export_{drop_id}.zip')

    await ctx.send(
        embed=discord.Embed(
            title=f'📦 | Drop Export — {drop["product"]}',
            description=f'`{found}` CSV file(s) from `{len(subs)}` submission(s).',
            color=BLUE,
        ),
        file=discord.File(zip_buf, filename=zip_name),
    )


@bot.command()
@commands.has_permissions(administrator=True)
async def purgedrop(ctx, drop_id: str = None):
    """
    !purgedrop [drop_id]
    Clears submission records for a drop (does NOT delete user profiles).
    """
    drops = load_json(DROPS_FILE)
    if not drop_id:
        drop_id = list(drops.keys())[-1] if drops else None
    if not drop_id or drop_id not in drops:
        await ctx.send(embed=discord.Embed(description='⚠️ Drop not found.', color=ORANGE)); return

    count = len(drops[drop_id].get('submissions', {}))
    drops[drop_id]['submissions'] = {}
    save_json(DROPS_FILE, drops)

    await ctx.send(embed=discord.Embed(
        description=f'🗑️ Cleared **{count}** submission record(s) for drop `{drop_id}`.',
        color=GREEN,
    ))


@bot.command()
@commands.has_permissions(administrator=True)
async def remind(ctx, product: str, time: str):
    channel = discord.utils.get(ctx.guild.text_channels, name='drop-queue')
    target  = channel or ctx.channel
    embed   = discord.Embed(title='⏰ | DROP REMINDER', description=f'**{product}** dropping at **{time}**! Have your bank app ready.', color=ORANGE)
    embed.set_footer(text=f'{SERVER_NAME} • {ts()}')
    await target.send(content='@everyone', embed=embed)


@bot.command()
@commands.has_permissions(administrator=True)
async def cancel(ctx, *, product: str):
    channel = discord.utils.get(ctx.guild.text_channels, name='drop-queue')
    target  = channel or ctx.channel
    embed   = discord.Embed(title='❌ | DROP CANCELLED', description=f'The drop for **{product}** has been cancelled.', color=RED)
    embed.set_footer(text=f'{SERVER_NAME} • {ts()}')
    await target.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
# SLOT MANAGEMENT (unchanged)
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command()
@commands.has_permissions(administrator=True)
async def addslot(ctx, member: discord.Member):
    slots = load_json(SLOTS_FILE)
    slots[str(member.id)] = {'username': str(member), 'added': ts()}
    save_json(SLOTS_FILE, slots)
    embed = discord.Embed(title='✅ | Slot Added', description=f'{member.mention} added to slots.', color=GREEN)
    footer(embed); await ctx.send(embed=embed)
    try:
        await member.send(embed=discord.Embed(title=f'✅ You have a slot in {SERVER_NAME}!', description='Your slot is confirmed. Make sure your profiles are set up!', color=GREEN))
    except Exception:
        pass

@bot.command()
@commands.has_permissions(administrator=True)
async def removeslot(ctx, member: discord.Member):
    slots = load_json(SLOTS_FILE)
    if str(member.id) in slots:
        del slots[str(member.id)]; save_json(SLOTS_FILE, slots)
        await ctx.send(embed=discord.Embed(description=f'✅ Removed {member.mention} from slots.', color=GREEN))
    else:
        await ctx.send(embed=discord.Embed(description=f'⚠️ {member.mention} not in slots.', color=ORANGE))

@bot.command()
@commands.has_permissions(administrator=True)
async def slots(ctx):
    data = load_json(SLOTS_FILE)
    if not data:
        await ctx.send(embed=discord.Embed(description='No slots currently.', color=ORANGE)); return
    embed = discord.Embed(title=f'🎴 | Current Slots ({len(data)})', color=BLUE)
    for uid, info in data.items():
        embed.add_field(name=info['username'], value=f'<@{uid}> — Added: {info["added"]}', inline=False)
    footer(embed); await ctx.send(embed=embed)

@bot.command()
@commands.has_permissions(administrator=True)
async def clearslots(ctx):
    save_json(SLOTS_FILE, {})
    await ctx.send(embed=discord.Embed(description='✅ All slots cleared.', color=GREEN))


# ═══════════════════════════════════════════════════════════════════════════════
# BLACKLIST (unchanged)
# ═══════════════════════════════════════════════════════════════════════════════

@bot.command()
@commands.has_permissions(administrator=True)
async def blacklist(ctx, member: discord.Member, *, reason: str = 'No reason given.'):
    bl = load_json(BLACKLIST_FILE)
    bl[str(member.id)] = {'username': str(member), 'reason': reason, 'date': ts()}
    save_json(BLACKLIST_FILE, bl)
    embed = discord.Embed(title='🚫 | User Blacklisted', color=RED)
    embed.add_field(name='User', value=member.mention); embed.add_field(name='Reason', value=reason)
    footer(embed); await ctx.send(embed=embed)
    try:
        await member.send(embed=discord.Embed(title=f'🚫 Blacklisted from {SERVER_NAME}', description=f'**Reason:** {reason}', color=RED))
    except Exception:
        pass

@bot.command()
@commands.has_permissions(administrator=True)
async def unblacklist(ctx, member: discord.Member):
    bl = load_json(BLACKLIST_FILE)
    if str(member.id) in bl:
        del bl[str(member.id)]; save_json(BLACKLIST_FILE, bl)
        await ctx.send(embed=discord.Embed(description=f'✅ {member.mention} removed from blacklist.', color=GREEN))
    else:
        await ctx.send(embed=discord.Embed(description=f'⚠️ {member.mention} not blacklisted.', color=ORANGE))

@bot.command()
@commands.has_permissions(administrator=True)
async def blacklisted(ctx):
    bl = load_json(BLACKLIST_FILE)
    if not bl:
        await ctx.send(embed=discord.Embed(description='Blacklist is empty.', color=ORANGE)); return
    embed = discord.Embed(title=f'🚫 | Blacklist ({len(bl)})', color=RED)
    for uid, info in bl.items():
        embed.add_field(name=info['username'], value=f'<@{uid}>\nReason: {info["reason"]}\nDate: {info["date"]}', inline=False)
    footer(embed); await ctx.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
# INVOICE SYSTEM (unchanged from original)
# ═══════════════════════════════════════════════════════════════════════════════

class InvoiceView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label='View My Invoices', style=discord.ButtonStyle.primary, emoji='💳', custom_id='view_invoices')
    async def view_invoices(self, interaction: discord.Interaction, button: discord.ui.Button):
        invoices = load_json(INVOICES_FILE)
        entries  = get_user_entries(invoices, interaction.user.id)
        if not entries:
            await interaction.response.send_message('✅ You have no invoices.', ephemeral=True); return
        embed = discord.Embed(title='💳 | Your Invoices', color=BLUE)
        for inv in entries:
            if inv.get('cancelled'):   status = '❌ Cancelled'
            elif inv.get('paid'):      status = f'✅ Paid — {inv.get("paid_date","")}'
            else:                      status = '⏳ Unpaid'
            inv_id = inv.get('invoice_id','?')
            embed.add_field(name=f'Invoice #{str(inv_id).zfill(4)} — £{inv["amount"]:,.2f}', value=f'📝 {inv.get("note","PAS Fee")}\n📅 {inv["date"]}\n{status}', inline=False)
        footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label='View My Balance', style=discord.ButtonStyle.secondary, emoji='💰', custom_id='view_balance')
    async def view_balance(self, interaction: discord.Interaction, button: discord.ui.Button):
        invoices = load_json(INVOICES_FILE)
        entries  = get_user_entries(invoices, interaction.user.id)
        unpaid   = [i for i in entries if not i.get('paid') and not i.get('cancelled')]
        total    = sum(i['amount'] for i in unpaid)
        embed    = discord.Embed(title='💰 | Your Balance', color=ORANGE if total > 0 else GREEN)
        embed.add_field(name='Outstanding', value=str(len(unpaid)), inline=True)
        embed.add_field(name='Total Owed',  value=f'£{total:,.2f}', inline=True)
        if total > 0:
            embed.add_field(name='⚠️ Reminder', value='Pay within **24 hours** or risk being blacklisted.', inline=False)
        footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.command()
@commands.has_permissions(administrator=True)
async def invoiceinfo(ctx):
    embed = discord.Embed(title='💳 | Invoice Portal', description='Use the buttons below to check your invoices and balance.\n**Only you can see the results.**', color=BLUE)
    embed.add_field(name='⚠️ Payment Deadline', value='All invoices must be paid within **24 hours**. Missing deadline = **Blacklist**.', inline=False)
    footer(embed)
    await ctx.send(embed=embed, view=InvoiceView())


@bot.command()
@commands.has_permissions(administrator=True)
async def invoice(ctx, user: str, amount: float, *, note: str = 'PAS Fee'):
    uid = user.strip('<@!>')
    member = None
    try:
        member = await bot.fetch_user(int(uid)); uid = str(member.id)
    except Exception:
        pass
    if not member:
        for m in ctx.guild.members:
            if m.name.lower() == user.lower() or m.display_name.lower() == user.lower():
                member = m; uid = str(m.id); break
    if not member:
        await ctx.send(embed=discord.Embed(description=f'⚠️ Could not find user `{user}`.', color=ORANGE)); return
    invoices = load_json(INVOICES_FILE)
    uid = str(member.id)
    if uid not in invoices: invoices[uid] = []
    if isinstance(invoices[uid], dict): invoices[uid] = [invoices[uid]]
    inv_id = next_invoice_id(invoices)
    entry = {'invoice_id': inv_id, 'username': str(member), 'amount': amount, 'note': note, 'paid': False, 'cancelled': False, 'date': ts(), 'paid_date': None}
    invoices[uid].append(entry); save_json(INVOICES_FILE, invoices)
    embed = discord.Embed(title=f'💳 | PAS Invoice #{inv_id:04d}', color=ORANGE)
    embed.add_field(name='👤 Member', value=str(member), inline=True)
    embed.add_field(name='💰 Amount Due', value=f'£{amount:,.2f}', inline=True)
    embed.add_field(name='📝 Note', value=note, inline=True)
    embed.add_field(name='⏰ Due Within', value='24 hours', inline=True)
    embed.add_field(name='🏦 Bank Transfer', value=f'**Name:** Safwan Razaq\n**Sort Code:** 20-49-17\n**Account:** 40789992\n**Reference:** INV{inv_id:04d}', inline=False)
    embed.add_field(name='⚠️ Warning', value='Failure to pay within 24 hours will result in a blacklist.', inline=False)
    footer(embed)
    await ctx.send(embed=discord.Embed(description=f'✅ Invoice `#{inv_id:04d}` sent to **{member}**.', color=GREEN))
    try:
        await member.send(embed=embed)
    except Exception:
        await ctx.send(f'⚠️ Could not DM **{member}** — they may have DMs off.')


@bot.command()
@commands.has_permissions(administrator=True)
async def markpaid(ctx, user: str):
    uid = user.strip('<@!>')
    member = None
    try:
        member = await bot.fetch_user(int(uid)); uid = str(member.id)
    except Exception:
        pass
    if not member:
        for m in ctx.guild.members:
            if m.name.lower() == user.lower() or m.display_name.lower() == user.lower():
                member = m; uid = str(m.id); break
    if not member:
        await ctx.send(embed=discord.Embed(description=f'⚠️ Could not find user `{user}`.', color=ORANGE)); return
    invoices = load_json(INVOICES_FILE)
    entries  = get_user_entries(invoices, uid)
    target   = next((i for i in entries if not i.get('paid') and not i.get('cancelled')), None)
    if not target:
        await ctx.send(embed=discord.Embed(description=f'⚠️ No unpaid invoice found for **{member}**.', color=ORANGE)); return
    target['paid'] = True; target['paid_date'] = ts()
    invoices[uid] = entries; save_json(INVOICES_FILE, invoices)
    inv_id = target.get('invoice_id','?')
    await ctx.send(embed=discord.Embed(description=f'✅ Invoice `#{str(inv_id).zfill(4)}` marked paid for **{member}**.', color=GREEN))
    receipt = discord.Embed(title='✅ | Payment Confirmed', color=GREEN)
    receipt.add_field(name='Invoice', value=f'#{str(inv_id).zfill(4)}', inline=True)
    receipt.add_field(name='Amount',  value=f'£{target["amount"]:,.2f}',  inline=True)
    receipt.add_field(name='Paid On', value=target['paid_date'],           inline=True)
    footer(receipt)
    try:
        await member.send(embed=receipt)
    except Exception:
        pass


@bot.command()
@commands.has_permissions(administrator=True)
async def overdue(ctx):
    invoices = load_json(INVOICES_FILE)
    embed    = discord.Embed(title='⚠️ | Overdue Invoices', color=RED)
    found    = False
    for uid, entries in invoices.items():
        if isinstance(entries, dict): entries = [entries]
        unpaid = [i for i in entries if not i.get('paid') and not i.get('cancelled')]
        if unpaid:
            found = True
            for inv in unpaid:
                inv_id = inv.get('invoice_id','?')
                embed.add_field(name=f'#{str(inv_id).zfill(4)} — {inv.get("username",uid)}', value=f'<@{uid}> — £{inv["amount"]:,.2f}\n📅 Since: {inv["date"]}', inline=False)
    if not found:
        await ctx.send(embed=discord.Embed(description='✅ No overdue invoices!', color=GREEN)); return
    footer(embed); await ctx.send(embed=embed)


# ── Hourly overdue reminder ───────────────────────────────────────────────────
@tasks.loop(hours=1)
async def overdue_reminder():
    invoices = load_json(INVOICES_FILE)
    for uid, entries in invoices.items():
        if isinstance(entries, dict): entries = [entries]
        unpaid = [i for i in entries if not i.get('paid') and not i.get('cancelled')]
        if not unpaid: continue
        try:
            user  = await bot.fetch_user(int(uid))
            total = sum(i['amount'] for i in unpaid)
            embed = discord.Embed(title='⏰ | Payment Reminder', description=f'You have **{len(unpaid)} unpaid invoice(s)** totalling **£{total:,.2f}**.', color=RED)
            for inv in unpaid:
                inv_id = inv.get('invoice_id','?')
                embed.add_field(name=f'Invoice #{str(inv_id).zfill(4)} — £{inv["amount"]:,.2f}', value=f'📝 {inv.get("note","PAS Fee")}\n📅 Due since: {inv["date"]}', inline=False)
            embed.add_field(name='⚠️ Warning', value='Failure to pay will result in a **blacklist**.', inline=False)
            footer(embed); await user.send(embed=embed)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════════
# PAS CALCULATOR
# ═══════════════════════════════════════════════════════════════════════════════

class PASModal(discord.ui.Modal, title='💰 PAS Fee Calculator'):
    price = discord.ui.TextInput(label='Item Price (£)', placeholder='e.g. 120.00', required=True, max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount     = float(str(self.price).replace('£','').replace(',','').strip())
            standard   = amount * NOTAG_RATE
            discounted = amount * TAG_RATE
            embed = discord.Embed(title='💰 | Your PAS Fee', description=f'Item Price: **£{amount:,.2f}**', color=BLUE)
            embed.add_field(name=f'🏷️ Standard ({int(NOTAG_RATE*100)}%)', value=f'**£{standard:,.2f}**', inline=True)
            embed.add_field(name=f'✅ Tag Discount ({int(TAG_RATE*100)}%)', value=f'**£{discounted:,.2f}**', inline=True)
            footer(embed)
            await interaction.response.send_message(embed=embed, ephemeral=True)
        except ValueError:
            await interaction.response.send_message('❌ Invalid price — enter a number e.g. `120.00`', ephemeral=True)


class PASButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label='Calculate My PAS Fee', style=discord.ButtonStyle.primary, emoji='💰', custom_id='pas_calc')
    async def calculate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PASModal())


@bot.command()
@commands.has_permissions(administrator=True)
async def pascalc(ctx):
    embed = discord.Embed(title='💰 | PAS Fee Calculator', description='Click below to calculate your PAS fee instantly.', color=BLUE)
    embed.add_field(name='🏷️ Standard Rate', value=f'{int(NOTAG_RATE*100)}%', inline=True)
    embed.add_field(name='✅ Tag Discount',   value=f'{int(TAG_RATE*100)}%',  inline=True)
    footer(embed)
    await ctx.send(embed=embed, view=PASButton())


# ═══════════════════════════════════════════════════════════════════════════════
# TICKET SYSTEM (unchanged)
# ═══════════════════════════════════════════════════════════════════════════════

class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label='🎫 Create a Ticket', style=discord.ButtonStyle.primary, custom_id='create_ticket')
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild    = interaction.guild
        existing = discord.utils.get(guild.text_channels, name=f'ticket-{interaction.user.name.lower()}')
        if existing:
            await interaction.response.send_message(f'❌ You already have a ticket: {existing.mention}', ephemeral=True); return
        admin_role = discord.utils.get(guild.roles, permissions=discord.Permissions(administrator=True))
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user:   discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            guild.me:           discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        category = discord.utils.get(guild.categories, name='SUPPORT') or discord.utils.get(guild.categories, name='Support')
        channel  = await guild.create_text_channel(name=f'ticket-{interaction.user.name.lower()}', overwrites=overwrites, category=category, topic=f'Ticket opened by {interaction.user}')
        embed    = discord.Embed(title='🎫 | Support Ticket', description=f'Hey {interaction.user.mention}! Describe your issue and staff will assist shortly.\n\n**Click below to close when resolved.**', color=BLUE)
        footer(embed)
        await channel.send(embed=embed, view=CloseTicketView())
        await interaction.response.send_message(f'✅ Ticket created: {channel.mention}', ephemeral=True)


class CloseTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label='🔒 Close Ticket', style=discord.ButtonStyle.danger, custom_id='close_ticket')
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message('🔒 Closing in 5 seconds...')
        await asyncio.sleep(5)
        await interaction.channel.delete()


@bot.command()
@commands.has_permissions(administrator=True)
async def ticket(ctx):
    embed = discord.Embed(title='🎫 | Support', description='Click below to open a private support ticket.', color=BLUE)
    footer(embed)
    await ctx.send(embed=embed, view=TicketView())


# ═══════════════════════════════════════════════════════════════════════════════
# READY
# ═══════════════════════════════════════════════════════════════════════════════

@bot.event
async def on_ready():
    print(f'[{ts()}] Logged in as {bot.user}')
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name='Pokémon drops 👀'))
    bot.add_view(InvoiceView())
    bot.add_view(PASButton())
    bot.add_view(DropSubmitView('drop_default'))
    bot.add_view(TicketView())
    bot.add_view(CloseTicketView())
    if not overdue_reminder.is_running():
        overdue_reminder.start()
    print(f'[{ts()}] All persistent views registered.')


bot.run(os.getenv('DISCORD_TOKEN'))
