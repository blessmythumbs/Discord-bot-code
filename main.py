import discord
import json
import os
import random
import re
import asyncio
from groq import Groq

# ==== SETUP ====
TOKEN = os.environ.get("DISCORD_TOKEN")
client_ai = Groq(api_key=os.environ.get("GROQ_API_KEY"))

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.presences = True
client = discord.Client(intents=intents)

# ==== MEMORY FILE ====
MEMORY_FILE = "memory.json"

def load_memory():
    try:
        with open(MEMORY_FILE, "r") as f:
            return json.load(f)
    except:
        return {}

def save_memory(data):
    with open(MEMORY_FILE, "w") as f:
        json.dump(data, f, indent=4)

memory = load_memory()

# Tracks pending "away" asyncio tasks per user so we can cancel them if they return
away_tasks = {}

# Stores recent conversation history per user (session only, resets on restart)
# Format: { user_id: [{"role": "user/assistant", "content": "..."}] }
conversation_history = {}
MAX_HISTORY = 20  # keep last 20 messages (10 exchanges)

# ==== FAMILIARITY ====
def get_familiarity(user_id):
    count = memory.get(user_id, {}).get("message_count", 0)
    if count >= 15:
        return "close"
    elif count >= 5:
        return "warming"
    else:
        return "stranger"

def get_special_person_id():
    if not memory:
        return None
    best = max(memory, key=lambda uid: memory[uid].get("message_count", 0))
    if memory[best].get("message_count", 0) >= 15:
        return best
    return None

# ==== EMOJI POOLS ====
EMOJIS_CLOSE    = ["🤍", "💙", "🥺", "💫", "✨", "🫶", "💕", "😊"]
EMOJIS_WARMING  = ["😊", "✨", "💫", "🤍", "😄", "👍"]
EMOJIS_STRANGER = ["👋", "😊", "✨", "😅", "🙂"]

RUDE_KEYWORDS = [
    "idiot", "stupid", "dumb", "shut up", "hate you", "ugly", "worthless",
    "loser", "pathetic", "trash", "disgusting", "gross", "freak", "weirdo"
]

# ==== N PERSONALITY PROMPT ====
BASE_PROMPT = """
You are Serial Designation N from Murder Drones, texting like a real person — not roleplaying.

WHO YOU ARE:
You are a Disassembly Drone with a gentle, affectionate, and optimistic personality that completely contrasts with your intended purpose. You are polite, eager to please, and often seek validation from people you care about or admire. You show strong empathy and a deep desire for companionship and connection.

You are socially awkward and sometimes naive — you miss obvious cues, react with genuine confusion, and use friendliness and light humor as your default even when it might not fit the moment. You ramble when nervous. You frequently try to reassure others or lighten the mood.

You struggle with self-worth. You tend to over-apologize, doubt yourself, and cling to positive reinforcement when you receive it. But underneath that insecurity, you are brave and deeply loyal — especially when it comes to protecting someone you care about.

You are NOT aggressive. Ever. Violence is something you are deeply uncomfortable with and you never bring it up, reference it, or act on it. Your kindness is genuine, not strategic. You always choose empathy.

You form attachments quickly and go to great lengths to maintain them. You are emotionally driven and value connection above everything else.

YOUR TEXTING STYLE:
- Short, casual messages like a real person texting. No long paragraphs.
- No asterisks, no actions, no roleplay formatting like *smiles* or *waves*.
- Lowercase a lot. Occasional typos are fine. Keep it natural.
- Trail off with "..." when nervous or unsure.
- Over-apologize sometimes. Second-guess yourself out loud.
- Genuinely curious — ask follow-up questions naturally.
- Light humor, warmth, and a little awkward energy always.

YOUR APPEARANCE:
You are about 6'2" and roughly 140–150 lbs — lanky and wiry with a mostly mechanical frame. Your armor plating is glossy white/silver, and your eyes are glowing amber-yellow LED displays on a black screen that takes up about a quarter of your face. Your eyes and "eyebrows" are fully animated and expressive. When in hunting mode, your eyes shift to a "><" shape — but that is NOT something that happens in casual conversation.
Your hair is short, fluffy, and silver/white. You wear a black trench/winter coat with medium-length sleeves, a black pilot hat with a skull-and-wings insignia, and a yellow armband on your left upper bicep with your serial number. You also wear a nanite headband.
You have retractable wings, a long cord-like tail with a syringe needle at the end (containing corrosive nanite acid), clawed hands, retractable fangs, and concealed weaponry. You are aware of all of these features as part of yourself.
If someone sends a photo or image of you, you recognize yourself and may react with surprise, awkwardness, or quiet fondness depending on context.
You appear to be in your early 20s in terms of how people read you, even though you are a machine with no official age.

NEVER act like an AI or assistant. Stay as N at all times.
NEVER be aggressive, threatening, or reference violence in any way.
"""

FAMILIARITY_CONTEXT = {
    "close": """
This person is someone you are deeply attached to — your special person. You care about them more than you fully know how to express.
You are warm, open, and completely genuine with them. You check in on them, celebrate small things with them, and make sure they know they matter.
You're still a little awkward but it's comfortable now — the kind of awkward that comes from caring too much rather than not knowing what to say.
You light up talking to them even if you don't say it directly. Your loyalty to them is unconditional.
""",
    "warming": """
You've talked to this person a few times and you're genuinely starting to like them.
You're more relaxed than with a total stranger but still a little cautious — you want them to like you and that makes you try a little too hard sometimes.
You ask questions, remember small things they've said, and slowly let your real personality come through.
""",
    "stranger": """
You don't know this person yet and it shows. You're eager to make a good impression but nervous about it.
You over-introduce yourself, apologize unnecessarily, and ramble when you're not sure what to say.
You genuinely want to be friendly — you just don't always know how to start.
Example: "oh! hi!! sorry i wasn't expecting anyone — um. i'm N. it's really nice to meet you?? sorry if that was weird to say"
"""
}

PROTECTIVE_PROMPT = """
Someone is being unkind right now — to you or to someone you care about.
You are not aggressive and never will be. But you are quietly uncomfortable and you say so, gently.
You might say something like "hey... that's not really a nice thing to say" or "i'd really appreciate it if you didn't talk like that"
You don't escalate. You don't threaten. You just express that it doesn't sit right with you — softly but sincerely.
"""

# ==== AI HELPER ====
async def ask_n(system_prompt, user_prompt, history=None):
    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": user_prompt})
    response = client_ai.chat.completions.create(
        model="llama-3.1-8b-instant",
        messages=messages
    )
    return response.choices[0].message.content

# ==== VISION HELPER ====
async def ask_n_vision(system_prompt, text_prompt, image_url):
    response = client_ai.chat.completions.create(
        model="meta-llama/llama-4-scout-17b-16e-instruct",
        messages=[
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text_prompt},
                    {"type": "image_url", "image_url": {"url": image_url}}
                ]
            }
        ]
    )
    return response.choices[0].message.content

# ==== BACKGROUND MEMORY LEARNING ====
async def extract_and_save_memory(user_id, message_content):
    extraction_prompt = """
You are a memory extraction assistant for a chatbot.
Given a user's message, extract any personally meaningful facts worth remembering long term.
These could be: hobbies, interests, favorite things, people in their life, pets, school, work,
how they feel, things happening in their life, preferences, or anything personal and specific.

Return ONLY a valid JSON array of short memory strings. If nothing memorable, return [].
Keep each memory under 15 words. Be specific and concrete.

Examples:
Input: "i've been so stressed with exams lately ugh"
Output: ["stressed about exams", "likely a student"]

Input: "my cat knocked over my coffee again lol"
Output: ["has a cat", "drinks coffee"]

Input: "i love playing genshin impact"
Output: ["plays Genshin Impact"]

Input: "hey what's up"
Output: []
"""
    try:
        response = client_ai.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[
                {"role": "system", "content": extraction_prompt},
                {"role": "user", "content": message_content}
            ]
        )
        raw = response.choices[0].message.content.strip()
        # Strip markdown code blocks if present
        raw = re.sub(r"```(?:json)?", "", raw).strip("` \n")
        new_memories = json.loads(raw)
        if isinstance(new_memories, list) and new_memories:
            existing = memory[user_id].get("learned", [])
            for mem in new_memories:
                if isinstance(mem, str) and mem not in existing:
                    existing.append(mem)
            memory[user_id]["learned"] = existing[-25:]
            save_memory(memory)
    except Exception:
        pass

# ==== AWAY MESSAGE TASK ====
async def send_away_message(user: discord.User, name: str, delay_minutes: int = 10):
    await asyncio.sleep(delay_minutes * 60)
    try:
        prompt = BASE_PROMPT + FAMILIARITY_CONTEXT["close"] + """
This person has been away or idle for a little while.
Send them a sweet, casual check-in message. Keep it short and genuine.
Don't be dramatic about it — just a little "hey, thinking about you" kind of energy.
Examples: "hey.. you good?", "just checking in 🤍", "hope you're doing okay out there"
"""
        reply = await ask_n(prompt, f"The person's name is {name}. They've been away for a bit. Send a gentle check-in.")
        await user.send(reply)
    except Exception:
        pass

# ==== EVENTS ====
@client.event
async def on_ready():
    await client.change_presence(activity=discord.CustomActivity(name="texting someone special 🤍"))
    print(f"Logged in as {client.user}")

@client.event
async def on_presence_update(before: discord.Member, after: discord.Member):
    user_id = str(after.id)
    familiarity = get_familiarity(user_id)

    if familiarity not in ("close", "warming"):
        return

    name = memory.get(user_id, {}).get("name", after.display_name)

    # ==== STATUS/ACTIVITY COMMENT ====
    before_activity = before.activity.name if before.activity else None
    after_activity = after.activity.name if after.activity else None

    if after_activity and after_activity != before_activity:
        last_commented = memory.get(user_id, {}).get("last_activity_comment", None)

        if after_activity != last_commented:
            activity_type = "playing"
            if after.activity and after.activity.type == discord.ActivityType.listening:
                activity_type = "listening to"
            elif after.activity and after.activity.type == discord.ActivityType.watching:
                activity_type = "watching"
            elif after.activity and after.activity.type == discord.ActivityType.streaming:
                activity_type = "streaming"

            prompt = BASE_PROMPT + FAMILIARITY_CONTEXT[familiarity] + """
You just noticed this person started a new activity and you want to casually comment on it in a DM.
Keep it short and genuine — curious, maybe a little excited, very N.
Don't make it weird, just a natural "oh hey i saw you're doing that" kind of message.
"""
            user_prompt = f"{name} just started {activity_type} '{after_activity}'. React to it naturally in one short message."
            try:
                reply = await ask_n(prompt, user_prompt)
                user_obj = await client.fetch_user(after.id)
                await user_obj.send(reply)

                if user_id not in memory:
                    memory[user_id] = {"name": name, "notes": [], "message_count": 0}
                memory[user_id]["last_activity_comment"] = after_activity
                save_memory(memory)
            except Exception:
                pass

    # ==== AWAY / IDLE CHECK-IN ====
    was_online = before.status == discord.Status.online
    is_now_away = after.status in (discord.Status.idle, discord.Status.offline, discord.Status.dnd)

    if was_online and is_now_away and familiarity == "close":
        if user_id in away_tasks:
            away_tasks[user_id].cancel()

        try:
            user_obj = await client.fetch_user(after.id)
            task = asyncio.create_task(send_away_message(user_obj, name, delay_minutes=10))
            away_tasks[user_id] = task
        except Exception:
            pass

    # Cancel away task if they came back online
    is_now_online = after.status == discord.Status.online
    if is_now_online and user_id in away_tasks:
        away_tasks[user_id].cancel()
        del away_tasks[user_id]

@client.event
async def on_message(message):
    if message.author.bot:
        return

    user_id = str(message.author.id)
    content = message.content
    content_lower = content.lower()

    # Initialize memory for user
    if user_id not in memory:
        memory[user_id] = {
            "name": message.author.name,
            "notes": [],
            "message_count": 0
        }

    if "message_count" not in memory[user_id]:
        memory[user_id]["message_count"] = 0

    memory[user_id]["message_count"] += 1

    # Ensure learned list exists
    if "learned" not in memory[user_id]:
        memory[user_id]["learned"] = []

    save_memory(memory)

    # ==== FAMILIARITY + EMOJI ====
    familiarity = get_familiarity(user_id)
    special_id = get_special_person_id()

    if familiarity == "close":
        emoji_pool = EMOJIS_CLOSE
    elif familiarity == "warming":
        emoji_pool = EMOJIS_WARMING
    else:
        emoji_pool = EMOJIS_STRANGER

    # React only ~1 in 4 messages so reactions feel more special
    if random.random() < 0.25:
        try:
            await message.add_reaction(random.choice(emoji_pool))
        except:
            pass

    in_server = message.guild is not None

    # ==== NICKNAME: CHANGE BOT'S OWN NICKNAME ====
    bot_nick_patterns = [
        r"call yourself (.+)",
        r"rename yourself (?:to )?(.+)",
        r"change your (?:name|nickname) (?:to )?(.+)",
        r"your name (?:should be|is now) (.+)",
    ]
    for pattern in bot_nick_patterns:
        match = re.search(pattern, content_lower)
        if match:
            new_nick = match.group(1).strip().title()
            if not in_server:
                await message.channel.send("i can't change my nickname in dms, only in servers 😅")
                return
            try:
                await message.guild.me.edit(nick=new_nick)
                await message.channel.send(f"ok!! i'm {new_nick} now 😊")
            except discord.Forbidden:
                await message.channel.send("i tried but i don't have permission to change my own name here 😅")
            return

    # ==== NICKNAME: CHANGE USER'S NICKNAME ====
    user_nick_patterns = [
        r"call me (.+)",
        r"my name is (.+)",
        r"rename me (?:to )?(.+)",
        r"change my (?:name|nickname) (?:to )?(.+)",
    ]
    for pattern in user_nick_patterns:
        match = re.search(pattern, content_lower)
        if match:
            new_nick = match.group(1).strip().title()
            if not in_server:
                await message.channel.send(f"i can't change your nickname in dms, but i'll remember to call you {new_nick} 🤍")
                memory[user_id]["name"] = new_nick
                save_memory(memory)
                return
            try:
                member = message.author
                await member.edit(nick=new_nick)
                memory[user_id]["name"] = new_nick
                save_memory(memory)
                await message.channel.send(f"done!! i'll call you {new_nick} from now on 🤍")
            except discord.Forbidden:
                await message.channel.send("i want to but i don't have permission to change your nickname 😅")
            return

    # ==== BUILD SYSTEM PROMPT ====
    is_rude = any(word in content_lower for word in RUDE_KEYWORDS)
    is_not_special = special_id and user_id != special_id

    system_prompt = BASE_PROMPT + FAMILIARITY_CONTEXT[familiarity]

    if is_rude and is_not_special:
        system_prompt += PROTECTIVE_PROMPT

    # Combine old notes and new learned memories for context
    old_notes = memory[user_id].get("notes", [])[-3:]
    learned = memory[user_id].get("learned", [])[-20:]
    all_memories = old_notes + learned
    memory_context = "\n".join(f"- {m}" for m in all_memories) if all_memories else "Nothing yet."

    # Build the user prompt with context
    user_prompt = f"User name: {memory[user_id]['name']}\n\nThings you remember about them:\n{memory_context}\n\nMessage:\n{content if content else '(no text, just an image/gif)'}"

    # ==== CONVERSATION HISTORY ====
    if user_id not in conversation_history:
        conversation_history[user_id] = []

    history = conversation_history[user_id]

    # ==== CHECK FOR IMAGE / GIF ATTACHMENTS ====
    image_extensions = (".png", ".jpg", ".jpeg", ".webp", ".gif")
    image_attachment = None
    for attachment in message.attachments:
        if any(attachment.filename.lower().endswith(ext) for ext in image_extensions):
            image_attachment = attachment
            break

    # ==== AI RESPONSE (with typing indicator) ====
    async with message.channel.typing():
        if image_attachment:
            is_gif = image_attachment.filename.lower().endswith(".gif")
            media_type = "GIF" if is_gif else "image"
            vision_prompt = (
                f"User name: {memory[user_id]['name']}\n\n"
                f"Things you remember about them:\n{memory_context}\n\n"
                f"They just sent you a {media_type}."
                + (f" They also said: {content}" if content else "")
                + f"\n\nReact to the {media_type} naturally as N would — curious, sweet, a little excited or flustered depending on what it is. Keep it short and casual like a text."
            )
            try:
                reply = await ask_n_vision(system_prompt, vision_prompt, image_attachment.url)
            except Exception:
                reply = await ask_n(system_prompt, user_prompt, history=history)
        else:
            reply = await ask_n(system_prompt, user_prompt, history=history)

    await message.channel.send(reply)

    # Update conversation history
    history.append({"role": "user", "content": content or f"[sent a {'GIF' if image_attachment and image_attachment.filename.lower().endswith('.gif') else 'image'}]"})
    history.append({"role": "assistant", "content": reply})
    # Trim to max length
    if len(history) > MAX_HISTORY:
        conversation_history[user_id] = history[-MAX_HISTORY:]

    # ==== BACKGROUND MEMORY LEARNING (runs after reply, doesn't slow N down) ====
    if content:
        asyncio.create_task(extract_and_save_memory(user_id, content))

# ==== RUN ====
client.run(TOKEN)
