import discord
from discord.ext import commands
import logging
import asyncio
import re
from typing import Optional
import json
import os
from datetime import datetime, timedelta
from database import mod_db
import difflib

logger = logging.getLogger(__name__)

# In-memory pet database
PET_DATABASE = {}
PET_DATA_FILE = "pet_values.json"

# Load existing pet data on startup
def load_pet_data():
    global PET_DATABASE
    try:
        if os.path.exists(PET_DATA_FILE):
            with open(PET_DATA_FILE, 'r') as f:
                PET_DATABASE = json.load(f)
            logger.info(f"Loaded {len(PET_DATABASE)} pets from database")
        else:
            PET_DATABASE = {}
            logger.info("No existing pet database found, starting fresh")
    except Exception as e:
        logger.error(f"Error loading pet data: {e}")
        PET_DATABASE = {}

# Save pet data to file
def save_pet_data():
    try:
        with open(PET_DATA_FILE, 'w') as f:
            json.dump(PET_DATABASE, f, indent=2)
        logger.info(f"Saved {len(PET_DATABASE)} pets to database")
    except Exception as e:
        logger.error(f"Error saving pet data: {e}")

# Pet name detection patterns for the exact format
PET_PATTERNS = [
    # Main pattern: "French Fry Ferret-13.25Q┆ Demand: Medium High ┆Image:..."
    r'([A-Za-z\s]+?)-([^┆\n]+?)┆\s*Demand:\s*([^┆\n]+)',
    # Backup patterns
    r'Pet-\s*([^┆\n]+).*?Value┆\s*([^┆\n]+).*?Demand:\s*([^┆\n]+)',
    r'([A-Za-z\s]+)\s*-\s*Value:\s*([^,\n]+),?\s*Demand:\s*([^\n]+)',
    r'([A-Za-z\s]+)\s*┆\s*([^┆\n]+)\s*┆\s*([^┆\n]+)',
    r'🐾\s*([A-Za-z\s]+)\s*.*?Value:\s*([^,\n]+).*?Demand:\s*([^\n]+)',
]

def get_similarity_score(name1, name2):
    """Calculate similarity score between two pet names"""
    name1 = name1.lower().strip()
    name2 = name2.lower().strip()
    
    # Exact match
    if name1 == name2:
        return 100
    
    # One contains the other
    if name1 in name2 or name2 in name1:
        return 80
    
    # Check word overlap
    words1 = set(name1.split())
    words2 = set(name2.split())
    common_words = words1.intersection(words2)
    
    if common_words:
        overlap_ratio = len(common_words) / max(len(words1), len(words2))
        return int(overlap_ratio * 70)
    
    # Character similarity (simple)
    common_chars = set(name1).intersection(set(name2))
    if common_chars:
        char_ratio = len(common_chars) / max(len(set(name1)), len(set(name2)))
        return int(char_ratio * 40)
    
    return 0

def find_best_pet_matches(search_name, max_results=5):
    """Find best matching pets with similarity scores"""
    matches = []
    
    for key, pet_data in PET_DATABASE.items():
        score = get_similarity_score(search_name, pet_data['name'])
        if score > 20:  # Minimum similarity threshold
            matches.append((pet_data, score))
    
    # Sort by similarity score (highest first)
    matches.sort(key=lambda x: x[1], reverse=True)
    return matches[:max_results]

async def process_pet_value_message(message, provided_image_url=None):
    """Process a message for pet value information"""
    content = message.content
    
    # Collect all images from the message
    image_urls = []
    
    # Check for image attachments
    if message.attachments:
        for attachment in message.attachments:
            if attachment.content_type and attachment.content_type.startswith('image/'):
                image_urls.append(attachment.url)
                logger.info(f"Found attachment image: {attachment.filename} - {attachment.url}")
    
    # Check for embedded images
    if message.embeds:
        for embed in message.embeds:
            if embed.image and embed.image.url:
                image_urls.append(embed.image.url)
                logger.info(f"Found embed image: {embed.image.url}")
            elif embed.thumbnail and embed.thumbnail.url:
                image_urls.append(embed.thumbnail.url)
                logger.info(f"Found embed thumbnail: {embed.thumbnail.url}")
    
    # If provided image URL, add it
    if provided_image_url:
        image_urls.append(provided_image_url)
    
    # Find all pets in this message first
    found_pets = []
    for pattern in PET_PATTERNS:
        matches = re.findall(pattern, content, re.IGNORECASE | re.MULTILINE)
        for match in matches:
            if len(match) >= 3:
                pet_name = match[0].strip()
                value = match[1].strip()
                demand = match[2].strip()
                
                # Clean up pet name - remove "lossless" prefix and other unwanted text
                pet_name = re.sub(r'^lossless\s*', '', pet_name, flags=re.IGNORECASE).strip()
                pet_name = re.sub(r'[^\w\s]', '', pet_name).strip()
                if len(pet_name) >= 2:
                    found_pets.append((pet_name, value, demand))
    
    # Assign images to pets - if multiple pets but only one image, only assign to the first pet
    for i, (pet_name, value, demand) in enumerate(found_pets):
        # Only assign image to the first pet if there's one image and multiple pets
        assigned_image = None
        if image_urls:
            if len(found_pets) == 1 or i == 0:
                # Single pet or first pet gets the image
                assigned_image = image_urls[0]
            elif i < len(image_urls):
                # Multiple images available, assign by index
                assigned_image = image_urls[i]
            # Otherwise, no image for this pet (multiple pets, single image, not first pet)
        
        # Store in database
        pet_key = pet_name.lower().replace(' ', '_')
        
        # Check if pet already exists and preserve single-pet image assignments
        if pet_key in PET_DATABASE and PET_DATABASE[pet_key].get('image_url'):
            existing_image = PET_DATABASE[pet_key]['image_url']
            
            # If this pet previously had an image from a single-pet message, keep it
            # Only override if the new assignment is also from a single-pet message
            if assigned_image and assigned_image != existing_image:
                if len(found_pets) == 1:
                    # New single-pet message - this is likely the correct image
                    logger.info(f"Pet {pet_name} - updating image from single-pet message")
                else:
                    # Multiple pets in message - keep existing image
                    logger.info(f"Pet {pet_name} - keeping existing image (multi-pet message)")
                    assigned_image = existing_image
            else:
                # Keep existing image
                assigned_image = existing_image
        
        PET_DATABASE[pet_key] = {
            'name': pet_name,
            'value': value,
            'demand': demand,
            'last_updated': message.created_at.isoformat(),
            'message_id': message.id,
            'image_url': assigned_image
        }
        
        if assigned_image:
            logger.info(f"Updated pet: {pet_name} - Value: {value} - Demand: {demand} - Image: YES")
        else:
            logger.info(f"Updated pet: {pet_name} - Value: {value} - Demand: {demand} - Image: NO")
    
    # Save data after processing
    if len(PET_DATABASE) % 10 == 0:  # Save every 10 updates
        save_pet_data()

# Pet weight formula - base weights at each age
BASE_WEIGHTS = {
    1: 1.00, 2: 1.09, 3: 1.18, 4: 1.27, 5: 1.36, 6: 1.45, 7: 1.55, 8: 1.64, 9: 1.73, 10: 1.82,
    11: 1.91, 12: 2.00, 13: 2.09, 14: 2.18, 15: 2.27, 16: 2.36, 17: 2.45, 18: 2.55, 19: 2.64, 20: 2.73,
    21: 2.82, 22: 2.91, 23: 3.00, 24: 3.09, 25: 3.18, 26: 3.27, 27: 3.36, 28: 3.45, 29: 3.55, 30: 3.64,
    31: 3.73, 32: 3.82, 33: 3.91, 34: 4.00, 35: 4.09, 36: 4.18, 37: 4.27, 38: 4.36, 39: 4.45, 40: 4.55,
    41: 4.64, 42: 4.73, 43: 4.82, 44: 4.91, 45: 5.00, 46: 5.09, 47: 5.18, 48: 5.27, 49: 5.36, 50: 5.45,
    51: 5.55, 52: 5.64, 53: 5.73, 54: 5.82, 55: 5.91, 56: 6.00, 57: 6.09, 58: 6.18, 59: 6.27, 60: 6.36,
    61: 6.45, 62: 6.55, 63: 6.64, 64: 6.73, 65: 6.82, 66: 6.91, 67: 7.00, 68: 7.09, 69: 7.18, 70: 7.27,
    71: 7.36, 72: 7.45, 73: 7.55, 74: 7.64, 75: 7.73, 76: 7.82, 77: 7.91, 78: 8.00, 79: 8.09, 80: 8.18,
    81: 8.27, 82: 8.36, 83: 8.45, 84: 8.55, 85: 8.64, 86: 8.73, 87: 8.82, 88: 8.91, 89: 9.00, 90: 9.09,
    91: 9.18, 92: 9.27, 93: 9.36, 94: 9.45, 95: 9.55, 96: 9.64, 97: 9.73, 98: 9.82, 99: 9.91, 100: 10.00
}

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=['gs.', 'gs '], intents=intents)

# Target channel ID for WFL reactions
TARGET_CHANNEL_ID = 1401169397850308708
# Pet values channel ID
PET_VALUES_CHANNEL_ID = 1391477739680301187
# Report channel ID
REPORT_CHANNEL_ID = 1403179951431094404

# Invite and message tracking
invite_cache = {}
user_invites = {}  # {user_id: {'invites': count, 'fake': count, 'rejoins': count, 'bonus': count}}
user_message_counts = {}  # {user_id: {'daily': count, 'weekly': count, 'monthly': count, 'last_message': datetime}}
daily_reset = None
weekly_reset = None
monthly_reset = None
WFL_PATTERN = re.compile(r'\bwfl\b', re.IGNORECASE)
last_reaction_time = {}
reaction_cooldown = 1

def reset_message_counts():
    """Reset message counts based on time periods"""
    global daily_reset, weekly_reset, monthly_reset
    now = datetime.utcnow()
    
    if daily_reset is None or now > daily_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['daily'] = 0
        daily_reset = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        logger.info("Reset daily message counts")
    
    if weekly_reset is None or now > weekly_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['weekly'] = 0
        days_ahead = 6 - now.weekday()  # Monday = 0, Sunday = 6
        weekly_reset = (now + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
        logger.info("Reset weekly message counts")
    
    if monthly_reset is None or now > monthly_reset:
        for user_id in user_message_counts:
            user_message_counts[user_id]['monthly'] = 0
        if now.month == 12:
            monthly_reset = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            monthly_reset = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
        logger.info("Reset monthly message counts")

async def cache_invites():
    """Cache all current invites for tracking"""
    global invite_cache
    try:
        if bot.guilds:
            invites = await bot.guilds[0].invites()
            invite_cache = {invite.code: {'uses': invite.uses, 'inviter': invite.inviter} for invite in invites}
            logger.info(f"Cached {len(invite_cache)} invites")
    except Exception as e:
        logger.error(f"Error caching invites: {e}")

def calculate_weight_multiplier(current_age, current_weight):
    if current_age not in BASE_WEIGHTS:
        return None
    base_weight_at_current_age = BASE_WEIGHTS[current_age]
    multiplier = current_weight / base_weight_at_current_age
    return multiplier

def predict_weights(current_age, current_weight, target_ages=None):
    multiplier = calculate_weight_multiplier(current_age, current_weight)
    if multiplier is None:
        return None
    
    if target_ages is None:
        target_ages = list(range(1, 101))
    
    predictions = {}
    for age in target_ages:
        if age in BASE_WEIGHTS:
            predicted_weight = BASE_WEIGHTS[age] * multiplier
            predictions[age] = round(predicted_weight, 2)
    
    return predictions

@bot.event
async def on_ready():
    logger.info(f'{bot.user} has connected to Discord!')
    logger.info(f'Bot is in {len(bot.guilds)} guilds')
    
    # Load pet database
    load_pet_data()
    
    # Initialize invite and message tracking
    await cache_invites()
    reset_message_counts()
    
    target_channel = bot.get_channel(TARGET_CHANNEL_ID)
    if target_channel:
        logger.info(f'Monitoring channel: {target_channel.name} ({target_channel.id})')
    else:
        logger.warning(f'Target channel {TARGET_CHANNEL_ID} not found')
    
    # Check pet values channel
    pet_values_channel = bot.get_channel(PET_VALUES_CHANNEL_ID)
    if pet_values_channel:
        logger.info(f'Monitoring pet values channel: {pet_values_channel.name} ({pet_values_channel.id})')
        
        # Scan existing messages in pet values channel on startup
        logger.info(f'Scanning existing messages in pet values channel...')
        try:
            message_count = 0
            async for message in pet_values_channel.history(limit=500):  # Scan last 500 messages
                if not message.author.bot:  # Skip bot messages
                    # Detect image in message first
                    image_url = None
                    if message.attachments:
                        for attachment in message.attachments:
                            if attachment.content_type and attachment.content_type.startswith('image/'):
                                image_url = attachment.url
                                logger.info(f"Found image attachment: {attachment.filename} - {image_url}")
                                break
                    
                    # Check for embedded images
                    if image_url is None and message.embeds:
                        for embed in message.embeds:
                            if embed.image and embed.image.url:
                                image_url = embed.image.url
                                logger.info(f"Found embed image: {image_url}")
                                break
                            elif embed.thumbnail and embed.thumbnail.url:
                                image_url = embed.thumbnail.url
                                logger.info(f"Found embed thumbnail: {image_url}")
                                break
                    
                    await process_pet_value_message(message, image_url)
                    message_count += 1
                    
                    # Process in batches to avoid rate limits
                    if message_count % 50 == 0:
                        await asyncio.sleep(1)
                        logger.info(f'Processed {message_count} messages so far...')
            
            unique_pets = len(set(pet['name'] for pet in PET_DATABASE.values()))
            logger.info(f'Startup scan complete! Found {unique_pets} unique pets from {message_count} messages')
            save_pet_data()  # Save after initial scan
            
        except Exception as e:
            logger.error(f'Error during startup message scan: {e}')
    else:
        logger.warning(f'Pet values channel {PET_VALUES_CHANNEL_ID} not found')

@bot.event
async def on_member_join(member):
    """Track invites when members join"""
    try:
        # Get current invites
        invites_after = await member.guild.invites()
        invites_after_dict = {invite.code: {'uses': invite.uses, 'inviter': invite.inviter} for invite in invites_after}
        
        # Find which invite was used
        used_invite = None
        for code, invite_data in invites_after_dict.items():
            if code in invite_cache:
                if invite_data['uses'] > invite_cache[code]['uses']:
                    used_invite = code
                    break
        
        # Initialize user invite tracking
        if used_invite:
            inviter_id = invites_after_dict[used_invite]['inviter'].id
            if inviter_id not in user_invites:
                user_invites[inviter_id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}
            
            # Check if this is a rejoin (user was in server before)
            account_age_days = (datetime.utcnow() - member.created_at.replace(tzinfo=None)).days
            is_fake = account_age_days < 7  # Account less than 7 days old
            is_rejoin = member.id in [m.id for m in member.guild.members if m != member]  # Check if was member before
            
            if is_fake:
                user_invites[inviter_id]['fake'] += 1
                logger.info(f"Fake invite detected: {member} invited by {invites_after_dict[used_invite]['inviter']}")
            elif is_rejoin:
                user_invites[inviter_id]['rejoins'] += 1
                logger.info(f"Rejoin detected: {member} invited by {invites_after_dict[used_invite]['inviter']}")
            else:
                user_invites[inviter_id]['invites'] += 1
                logger.info(f"Valid invite: {member} invited by {invites_after_dict[used_invite]['inviter']}")
        
        # Update cache
        invite_cache = invites_after_dict
        
    except Exception as e:
        logger.error(f"Error tracking invite for {member}: {e}")

@bot.event
async def on_member_remove(member):
    """Handle member leaves - could affect invite counts"""
    try:
        # Find who invited this user and decrement their count
        for inviter_id, data in user_invites.items():
            # This is simplified - in a real system you'd track who invited whom
            pass
        await cache_invites()  # Refresh invite cache
    except Exception as e:
        logger.error(f"Error handling member leave for {member}: {e}")

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    
    # Track message counts for users
    user_id = message.author.id
    if user_id not in user_message_counts:
        user_message_counts[user_id] = {'daily': 0, 'weekly': 0, 'monthly': 0, 'last_message': datetime.utcnow()}
    
    # Reset counts if needed
    reset_message_counts()
    
    # Increment message counts
    user_message_counts[user_id]['daily'] += 1
    user_message_counts[user_id]['weekly'] += 1
    user_message_counts[user_id]['monthly'] += 1
    user_message_counts[user_id]['last_message'] = datetime.utcnow()
    
    # Process commands first
    await bot.process_commands(message)
    
    # Monitor pet values channel for new pet data
    if message.channel.id == PET_VALUES_CHANNEL_ID:
        # Detect image in message first
        image_url = None
        if message.attachments:
            for attachment in message.attachments:
                if attachment.content_type and attachment.content_type.startswith('image/'):
                    image_url = attachment.url
                    logger.info(f"Found new image attachment: {attachment.filename} - {image_url}")
                    break
        
        # Check for embedded images
        if image_url is None and message.embeds:
            for embed in message.embeds:
                if embed.image and embed.image.url:
                    image_url = embed.image.url
                    logger.info(f"Found new embed image: {image_url}")
                    break
                elif embed.thumbnail and embed.thumbnail.url:
                    image_url = embed.thumbnail.url
                    logger.info(f"Found new embed thumbnail: {image_url}")
                    break
        
        await process_pet_value_message(message, image_url)
    
    # WFL reactions only in target channel
    if message.channel.id == TARGET_CHANNEL_ID:
        if WFL_PATTERN.search(message.content):
            # Rate limiting
            current_time = asyncio.get_event_loop().time()
            if (message.channel.id in last_reaction_time and 
                current_time - last_reaction_time[message.channel.id] < reaction_cooldown):
                return
            
            last_reaction_time[message.channel.id] = current_time
            
            # Add reactions
            reactions = ['W1', 'F1', 'L1']
            try:
                for emoji_name in reactions:
                    emoji = discord.utils.get(message.guild.emojis, name=emoji_name)
                    if emoji:
                        await message.add_reaction(emoji)
                        logger.info(f'Added reaction :{emoji_name}: to message {message.id}')
                    await asyncio.sleep(0.5)
            except Exception as e:
                logger.error(f'Error adding reactions: {e}')

@bot.command()
async def petweight(ctx, current_age: int, current_weight: float, target_age: Optional[int] = None):
    """Calculate pet weight at different ages"""
    try:
        if current_age < 1 or current_age > 100:
            await ctx.send("❌ Pet Age must be between 1 and 100")
            return
        
        if current_weight <= 0:
            await ctx.send("❌ Pet Weight must be greater than 0")
            return
        
        if target_age is not None:
            if target_age < 1 or target_age > 100:
                await ctx.send("❌ Pet Target age must be between 1 and 100")
                return
            
            predictions = predict_weights(current_age, current_weight, [target_age])
            if predictions is None:
                await ctx.send("❌ Invalid Pet age provided")
                return
            
            predicted_weight = predictions[target_age]
            
            embed = discord.Embed(title="🐾 Pet Weight Prediction", color=0xFFC916)
            embed.add_field(name="Current Info", value=f"Age: {current_age} | Weight: {current_weight} kg", inline=False)
            embed.add_field(name=f"Predicted Weight at Age {target_age}", value=f"**{predicted_weight} kg**", inline=False)
            
            await ctx.send(embed=embed)
        
        else:
            predictions = predict_weights(current_age, current_weight)
            if predictions is None:
                await ctx.send("❌ Invalid age provided")
                return
            
            # Show current age + next 10 ages
            key_ages = []
            for age in range(current_age, min(current_age + 11, 101)):
                if age in predictions:
                    key_ages.append(age)
            
            if len(key_ages) < 10:
                for age in range(max(1, current_age - 5), current_age):
                    if age in predictions and age not in key_ages:
                        key_ages.insert(0, age)
            
            key_ages = sorted(key_ages)[:10]
            
            embed = discord.Embed(title="🐾 Pet Weight Progression", color=0xFFC916)

            embed.add_field(name="Current Info", value=f"Age: {current_age} | Weight: {current_weight} kg", inline=False)
            
            weight_text = ""
            for age in key_ages:
                marker = " ← **Current**" if age == current_age else ""
                weight_text += f"Age {age}: {predictions[age]} kg{marker}\n"
            
            embed.add_field(name="Weight Predictions", value=weight_text, inline=False)
            embed.add_field(name="💡 Tip", value="Use `gs.petweight <age> <weight> <target_age>` to predict weight at a specific age", inline=False)
            
            await ctx.send(embed=embed)
            
    except ValueError:
        await ctx.send("❌ Please provide valid numbers for age and weight")
    except Exception as e:
        logger.error(f"Error in petweight command: {e}")
        await ctx.send("❌ An error occurred while calculating weights")

@bot.command(aliases=['v', 'value', 'val'])
async def petvalue(ctx, *, pet_name: str):
    """Look up pet value information"""
    try:
        # Clean and normalize the pet name
        clean_name = re.sub(r'[^\w\s]', '', pet_name).strip().lower().replace(' ', '_')
        
        # Search for exact match first
        if clean_name in PET_DATABASE:
            pet_data = PET_DATABASE[clean_name]
            
            # Create embed with specified gold color
            embed = discord.Embed(title=pet_data['name'], color=0xFFC916)
            embed.add_field(name="Value:", value=f"{pet_data['value']} 🪙", inline=False)
            embed.add_field(name="Demand:", value=pet_data['demand'], inline=False)
            
            # Add pet image thumbnail if available
            if 'image_url' in pet_data and pet_data['image_url']:
                embed.set_thumbnail(url=pet_data['image_url'])
                logger.info(f"Displaying image for {pet_data['name']}: {pet_data['image_url'][:50]}...")
            
            # Add footer with bot info
            embed.set_footer(text="🔥Game Services • AUTO-SCAN ALL MESSAGES")
            
            await ctx.send(embed=embed)
            logger.info(f'Found exact match for pet: {pet_name}')
            return
        
        # If no exact match, find best matches using similarity scoring
        best_matches = find_best_pet_matches(pet_name, max_results=5)
        
        if best_matches:
            if len(best_matches) == 1:
                pet_data = best_matches[0][0]  # Get the pet data from the tuple
                
                # Create embed with specified gold color
                embed = discord.Embed(title=pet_data['name'], color=0xFFC916)
                embed.add_field(name="Value:", value=f"{pet_data['value']} 🪙", inline=False)
                embed.add_field(name="Demand:", value=pet_data['demand'], inline=False)
                
                # Add pet image thumbnail if available
                if 'image_url' in pet_data and pet_data['image_url']:
                    embed.set_thumbnail(url=pet_data['image_url'])
                    logger.info(f"Displaying image for {pet_data['name']}: {pet_data['image_url'][:50]}...")
                
                # Add footer with bot info
                embed.set_footer(text="🔥Game Services • AUTO-SCAN ALL MESSAGES")
                
                await ctx.send(embed=embed)
                logger.info(f'Found best match for pet: {pet_name}')
            else:
                # Multiple matches found - show top matches with similarity scores
                match_list = ""
                for pet_data, score in best_matches:
                    match_list += f"• **{pet_data['name']}** ({score}% match)\n"
                
                embed = discord.Embed(title="🔍 Multiple Pets Found", color=0xFFC916)
                embed.add_field(name=f"Found {len(best_matches)} matches for '{pet_name}':", value=match_list, inline=False)
                embed.add_field(name="💡 Tip", value="Use the exact pet name for best results", inline=False)
                embed.set_footer(text="🔥Game Services • AUTO-SCAN ALL MESSAGES")
                
                await ctx.send(embed=embed)
                logger.info(f'Found {len(best_matches)} matches for pet: {pet_name}')
        else:
            embed = discord.Embed(title="❌ Pet Not Found", color=0xFFC916)
            embed.add_field(name="No Results", value=f"Could not find any pets matching '{pet_name}'", inline=False)
            embed.add_field(name="💡 Tips", value="• Check your spelling\n• Try using fewer words\n• The pet might not be in our database yet", inline=False)
            
            await ctx.send(embed=embed)
            logger.info(f'No matches found for pet: {pet_name}')
            
    except Exception as e:
        logger.error(f"Error in petvalue command: {e}")
        await ctx.send("❌ An error occurred while looking up pet values")

@bot.command(aliases=['pets', 'list'])
async def petlist(ctx, page: int = 1):
    """List all pets in the database"""
    try:
        if not PET_DATABASE:
            await ctx.send("❌ No pets found in database")
            return
        
        pets_per_page = 20
        total_pets = len(PET_DATABASE)
        total_pages = (total_pets + pets_per_page - 1) // pets_per_page
        
        if page < 1 or page > total_pages:
            await ctx.send(f"❌ Invalid page number. Pages available: 1-{total_pages}")
            return
        
        start_idx = (page - 1) * pets_per_page
        end_idx = start_idx + pets_per_page
        
        pets = list(PET_DATABASE.values())[start_idx:end_idx]
        
        embed = discord.Embed(title="🐾 Pet Database", color=0x0099ff)
        embed.add_field(name="Total Pets", value=f"{total_pets} pets", inline=True)
        embed.add_field(name="Page", value=f"{page}/{total_pages}", inline=True)
        
        pet_list = ""
        for pet in pets:
            pet_list += f"**{pet['name']}** - {pet['value']} | {pet['demand']}\n"
        
        embed.add_field(name="Pets", value=pet_list or "No pets on this page", inline=False)
        embed.add_field(name="💡 Usage", value=f"Use `gs.v <name>` to get detailed info\nUse `gs.petlist {page + 1}` for next page" if page < total_pages else "Use `gs.v <name>` to get detailed info", inline=False)
        
        await ctx.send(embed=embed)
        
    except Exception as e:
        logger.error(f"Error in petlist command: {e}")
        await ctx.send("❌ An error occurred while listing pets")

# Moderation confirmation views
class ReportConfirmationView(discord.ui.View):
    def __init__(self, user, reporter, reason, report_channel, report_embed):
        super().__init__(timeout=300)
        self.user = user
        self.reporter = reporter
        self.reason = reason
        self.report_channel = report_channel
        self.report_embed = report_embed
        self.confirmed = None
    
    @discord.ui.button(label="Submit Report", style=discord.ButtonStyle.danger, emoji="🚨")
    async def submit_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.reporter:
            await interaction.response.send_message("Only the reporter can submit this report.", ephemeral=True)
            return
        
        self.confirmed = True
        
        # Send to report channel with staff moderation view
        staff_view = StaffModerationView(self.user, self.reporter, self.reason)
        await self.report_channel.send(embed=self.report_embed, view=staff_view)
        
        # Confirmation to reporter
        confirm_embed = discord.Embed(
            title="✅ Report Submitted Successfully",
            description=f"Your report against {self.user.mention} has been sent to the moderation team.",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        confirm_embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        confirm_embed.add_field(name="⏱️ Next Steps", 
                               value="Our moderation team will review this report. Thank you for helping keep our community safe!", 
                               inline=False)
        confirm_embed.set_footer(text=f"🔥 Game Services Report System • Report ID: {interaction.message.id}")
        
        await interaction.response.edit_message(embed=confirm_embed, view=None)
        self.stop()
    
    @discord.ui.button(label="Cancel Report", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.reporter:
            await interaction.response.send_message("Only the reporter can cancel this report.", ephemeral=True)
            return
        
        self.confirmed = False
        cancel_embed = discord.Embed(
            title="❌ Report Cancelled",
            description="Your report has been cancelled and will not be sent to the moderation team.",
            color=0x808080
        )
        await interaction.response.edit_message(embed=cancel_embed, view=None)
        self.stop()

class StaffModerationView(discord.ui.View):
    def __init__(self, reported_user, reporter, reason):
        super().__init__(timeout=3600)  # 1 hour timeout
        self.reported_user = reported_user
        self.reporter = reporter
        self.reason = reason
    
    @discord.ui.button(label="Approve Report", style=discord.ButtonStyle.success, emoji="✅")
    async def approve_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("You don't have permission to moderate reports.", ephemeral=True)
            return
        
        # Create moderation action view
        mod_view = QuickModerationView(self.reported_user, interaction.user, self.reason, self.reporter)
        
        embed = discord.Embed(
            title="✅ Report Approved - Choose Action",
            description=f"Report against {self.reported_user.mention} has been approved by {interaction.user.mention}",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="📋 Original Reason", value=self.reason, inline=False)
        embed.add_field(name="👤 Reporter", value=self.reporter.mention, inline=True)
        embed.add_field(name="👮 Reviewing Staff", value=interaction.user.mention, inline=True)
        embed.set_footer(text="🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=mod_view)
    
    @discord.ui.button(label="Deny Report", style=discord.ButtonStyle.danger, emoji="❌")
    async def deny_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("You don't have permission to moderate reports.", ephemeral=True)
            return
        
        embed = discord.Embed(
            title="❌ Report Denied",
            description=f"Report against {self.reported_user.mention} has been denied by {interaction.user.mention}",
            color=0x808080,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="📋 Original Reason", value=self.reason, inline=False)
        embed.add_field(name="👤 Reporter", value=self.reporter.mention, inline=True)
        embed.add_field(name="👮 Reviewing Staff", value=interaction.user.mention, inline=True)
        embed.add_field(name="📝 Status", value="No action taken - Report deemed invalid", inline=False)
        embed.set_footer(text="🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=None)

class QuickModerationView(discord.ui.View):
    def __init__(self, user, moderator, reason, reporter):
        super().__init__(timeout=1800)  # 30 minutes timeout
        self.user = user
        self.moderator = moderator
        self.reason = f"Report violation: {reason}"
        self.reporter = reporter
    
    @discord.ui.button(label="Warn", style=discord.ButtonStyle.secondary, emoji="⚠️")
    async def quick_warn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "warn")
    
    @discord.ui.button(label="Mute 5m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_5m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "5m")
    
    @discord.ui.button(label="Mute 10m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_10m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "10m")
    
    @discord.ui.button(label="Mute 20m", style=discord.ButtonStyle.primary, emoji="🔇")
    async def quick_mute_20m(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "mute", "20m")
    
    @discord.ui.button(label="Kick", style=discord.ButtonStyle.danger, emoji="👢")
    async def quick_kick(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.execute_quick_action(interaction, "kick")
    
    async def execute_quick_action(self, interaction, action_type, duration=None):
        try:
            if action_type == "warn":
                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="warn",
                    reason=self.reason
                )
                title = "⚠️ Warning Issued"
                
            elif action_type == "mute":
                duration_minutes = parse_duration(duration)
                timeout_duration = timedelta(minutes=duration_minutes)
                await self.user.timeout(timeout_duration, reason=self.reason)
                
                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="mute",
                    reason=self.reason,
                    duration_minutes=duration_minutes
                )
                title = f"🔇 User Muted for {duration}"
                
            elif action_type == "kick":
                await interaction.guild.kick(self.user, reason=self.reason)
                action_id = mod_db.add_moderation_action(
                    user_id=self.user.id,
                    moderator_id=self.moderator.id,
                    server_id=interaction.guild.id,
                    action_type="kick",
                    reason=self.reason
                )
                title = "👢 User Kicked"
            
            # Send DM to user
            dm_success = await self.send_dm_notification(action_type, duration)
            
            # Create success embed
            embed = discord.Embed(
                title=f"{title} Successfully",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
            embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
            embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
            embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
            embed.add_field(name="👤 Original Reporter", value=self.reporter.mention, inline=True)
            embed.set_footer(text="🔥 Game Services Moderation System")
            
            await interaction.response.edit_message(embed=embed, view=None)
            
        except Exception as e:
            logger.error(f"Error executing quick action {action_type}: {e}")
            await interaction.response.send_message(f"Error executing {action_type}: {str(e)}", ephemeral=True)
    
    async def send_dm_notification(self, action_type, duration=None):
        try:
            if action_type == "warn":
                title = "⚠️ You Have Been Warned"
                description = "You have been warned in the server"
            elif action_type == "mute":
                title = "🔇 You Have Been Muted"
                description = "You have been muted from the server"
            elif action_type == "kick":
                title = "👢 You Have Been Kicked"
                description = "You have been kicked from the server"
            
            embed = discord.Embed(
                title=title,
                description=description,
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="🏠 Server", value=f"{self.moderator.guild.name} (Roblox)", inline=True)
            embed.add_field(name="👤 Moderator", value=f"{self.moderator} (on study arc)", inline=True)
            if duration:
                embed.add_field(name="⏱️ Duration", value=duration, inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(
                name="🚨 Appeal Process", 
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR", 
                inline=False
            )
            embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))
            
            await self.user.send(embed=embed)
            return True
        except Exception as e:
            logger.error(f"Error sending DM to {self.user}: {e}")
            return False

class ConfirmationView(discord.ui.View):
    def __init__(self, action_type, user, moderator, reason, duration=None):
        super().__init__(timeout=60.0)
        self.action_type = action_type
        self.user = user
        self.moderator = moderator
        self.reason = reason
        self.duration = duration
        self.confirmed = None
        
    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger, emoji="✅")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.moderator:
            await interaction.response.send_message("Only the moderator can confirm this action.", ephemeral=True)
            return
            
        self.confirmed = True
        
        try:
            # Execute the moderation action
            if self.action_type == "warn":
                await self.execute_warn(interaction)
            elif self.action_type == "mute":
                await self.execute_mute(interaction)
            elif self.action_type == "ban":
                await self.execute_ban(interaction)
            elif self.action_type == "kick":
                await self.execute_kick(interaction)
                
        except Exception as e:
            await interaction.response.send_message(f"Error executing {self.action_type}: {e}", ephemeral=True)
            logger.error(f"Error executing {self.action_type}: {e}")
        
        self.stop()
    
    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.moderator:
            await interaction.response.send_message("Only the moderator can cancel this action.", ephemeral=True)
            return
            
        self.confirmed = False
        embed = discord.Embed(
            title="Action Cancelled",
            description=f"{self.action_type.title()} action cancelled.",
            color=0x808080
        )
        await interaction.response.edit_message(embed=embed, view=None)
        self.stop()
    
    async def execute_warn(self, interaction):
        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="warn",
            reason=self.reason
        )
        
        # DM the user
        dm_success = await self.send_dm_notification("warned")
        
        # Create success embed
        embed = discord.Embed(
            title="⚠️ Warning Issued Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=None)
    
    async def execute_mute(self, interaction):
        # Get timeout duration
        duration_minutes = None
        if self.duration:
            if self.duration.lower() == "permanent":
                timeout_duration = timedelta(days=28)  # Discord max
                duration_minutes = 28 * 24 * 60
            else:
                # Parse duration (e.g., "1h", "30m", "2d")
                duration_minutes = parse_duration(self.duration)
                timeout_duration = timedelta(minutes=duration_minutes)
        else:
            timeout_duration = timedelta(hours=1)  # Default 1 hour
            duration_minutes = 60
        
        # Apply Discord timeout
        await self.user.timeout(timeout_duration, reason=self.reason)
        
        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="mute",
            reason=self.reason,
            duration_minutes=duration_minutes
        )
        
        # DM the user
        dm_success = await self.send_dm_notification("muted", duration_text)
        
        # Create success embed
        duration_text = format_duration(duration_minutes) if duration_minutes else "1 hour"
        embed = discord.Embed(
            title="🔇 User Muted Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="⏱️ Duration", value=duration_text, inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=None)
    
    async def execute_ban(self, interaction):
        # Store in database first
        duration_minutes = None
        if self.duration and self.duration.lower() != "permanent":
            duration_minutes = parse_duration(self.duration)
        
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="ban",
            reason=self.reason,
            duration_minutes=duration_minutes
        )
        
        # DM the user before banning
        dm_success = await self.send_dm_notification("banned", format_duration(duration_minutes) if duration_minutes else "Permanent")
        
        # Execute ban
        await interaction.guild.ban(self.user, reason=self.reason, delete_message_days=1)
        
        # Create success embed
        duration_text = format_duration(duration_minutes) if duration_minutes else "Permanent"
        embed = discord.Embed(
            title="🔨 User Banned Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="⏱️ Duration", value=duration_text, inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=None)
    
    async def execute_kick(self, interaction):
        # Store in database
        action_id = mod_db.add_moderation_action(
            user_id=self.user.id,
            moderator_id=self.moderator.id,
            server_id=interaction.guild.id,
            action_type="kick",
            reason=self.reason
        )
        
        # DM the user before kicking
        dm_success = await self.send_dm_notification("kicked")
        
        # Execute kick
        await interaction.guild.kick(self.user, reason=self.reason)
        
        # Create success embed
        embed = discord.Embed(
            title="👢 User Kicked Successfully",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="👤 User", value=f"{self.user.mention} ({self.user})", inline=False)
        embed.add_field(name="👮 Moderator", value=f"{self.moderator.mention}", inline=True)
        embed.add_field(name="📋 Reason", value=self.reason, inline=False)
        embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
        embed.add_field(name="💬 DM Status", value="✅ Sent" if dm_success else "❌ Failed", inline=True)
        embed.add_field(name="📊 Database", value="✅ Logged", inline=True)
        embed.set_footer(text=f"🔥 Game Services Moderation System")
        
        await interaction.response.edit_message(embed=embed, view=None)
    
    async def send_dm_notification(self, action_type, duration=None):
        """Send DM notification to the user and return success status"""
        try:
            # Create the title based on action type
            if action_type == "banned":
                title = "❌ You Have Been Banned"
                description = "You have been banned from the server"
            elif action_type == "muted":
                title = "🔇 You Have Been Muted"
                description = "You have been muted from the server"
            elif action_type == "warned":
                title = "⚠️ You Have Been Warned"
                description = "You have been warned in the server"
            elif action_type == "kicked":
                title = "👢 You Have Been Kicked"
                description = "You have been kicked from the server"
            else:
                title = f"You have been {action_type}"
                description = f"You have been {action_type} from the server"
            
            embed = discord.Embed(
                title=title,
                description=description,
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            embed.add_field(name="🏠 Server", value=f"{self.moderator.guild.name} (Roblox)", inline=True)
            embed.add_field(name="👤 Moderator", value=f"{self.moderator} (on study arc)", inline=True)
            if duration:
                embed.add_field(name="⏱️ Duration", value=duration, inline=True)
            embed.add_field(name="📋 Reason", value=self.reason, inline=False)
            embed.add_field(
                name="🚨 Appeal Process", 
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR", 
                inline=False
            )
            embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))
            
            await self.user.send(embed=embed)
            return True
        except discord.Forbidden:
            logger.info(f"Could not DM {self.user} - DMs disabled")
            return False
        except Exception as e:
            logger.error(f"Error sending DM to {self.user}: {e}")
            return False

# Utility functions
def parse_duration(duration_str):
    """Parse duration string like '1h', '30m', '2d' into minutes"""
    if not duration_str:
        return None
    
    duration_str = duration_str.lower().strip()
    if duration_str == "permanent":
        return None
    
    # Extract number and unit
    match = re.match(r'(\d+)([mhd])', duration_str)
    if not match:
        return 60  # Default 1 hour
    
    number, unit = match.groups()
    number = int(number)
    
    if unit == 'm':
        return number
    elif unit == 'h':
        return number * 60
    elif unit == 'd':
        return number * 24 * 60
    
    return 60

def format_duration(minutes):
    """Format minutes into readable duration"""
    if not minutes:
        return "Permanent"
    
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    elif minutes < 1440:  # Less than a day
        hours = minutes // 60
        remaining_minutes = minutes % 60
        if remaining_minutes:
            return f"{hours} hour{'s' if hours != 1 else ''} {remaining_minutes} minute{'s' if remaining_minutes != 1 else ''}"
        else:
            return f"{hours} hour{'s' if hours != 1 else ''}"
    else:  # Days
        days = minutes // 1440
        remaining_hours = (minutes % 1440) // 60
        if remaining_hours:
            return f"{days} day{'s' if days != 1 else ''} {remaining_hours} hour{'s' if remaining_hours != 1 else ''}"
        else:
            return f"{days} day{'s' if days != 1 else ''}"

# Moderation commands
@bot.command(name="gs.warn", aliases=["warn"])
async def warn_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Warn a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to warn users.")
        return
    
    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot warn users with equal or higher roles.")
        return
    
    # Create confirmation embed
    embed = discord.Embed(
        title="⚠️ Confirm Warning",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")
    
    view = ConfirmationView("warn", user, ctx.author, reason)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.mute", aliases=["mute"])
async def mute_user(ctx, user: discord.Member, duration="1h", *, reason="No reason provided"):
    """Mute a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.moderate_members:
        await ctx.send("You don't have permission to mute users.")
        return
    
    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot mute users with equal or higher roles.")
        return
    
    # Create confirmation embed
    embed = discord.Embed(
        title="🔇 Confirm Mute",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Duration", value=duration, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")
    
    view = ConfirmationView("mute", user, ctx.author, reason, duration)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.ban", aliases=["ban"])
async def ban_user(ctx, user: discord.Member, duration="permanent", *, reason="No reason provided"):
    """Ban a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.ban_members:
        await ctx.send("You don't have permission to ban users.")
        return
    
    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot ban users with equal or higher roles.")
        return
    
    # Create confirmation embed
    embed = discord.Embed(
        title="🔨 Confirm Ban",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Duration", value=duration, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")
    
    view = ConfirmationView("ban", user, ctx.author, reason, duration)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.kick", aliases=["kick"])
async def kick_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Kick a user with 2-step confirmation"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to kick users.")
        return
    
    if user.top_role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
        await ctx.send("You cannot kick users with equal or higher roles.")
        return
    
    # Create confirmation embed
    embed = discord.Embed(
        title="👢 Confirm Kick",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="User", value=f"{user.mention} ({user})", inline=False)
    embed.add_field(name="Moderator", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="🔥 Click Confirm to proceed or Cancel to abort")
    
    view = ConfirmationView("kick", user, ctx.author, reason)
    await ctx.send(embed=embed, view=view)

@bot.command(name="gs.unmute", aliases=["unmute"])
async def unmute_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Unmute a user"""
    if not ctx.author.guild_permissions.moderate_members:
        await ctx.send("You don't have permission to unmute users.")
        return
    
    try:
        if not user.is_timed_out():
            await ctx.send(f"{user.mention} is not currently muted.")
            return
            
        # Remove timeout
        await user.timeout(None, reason=f"Unmuted by {ctx.author}: {reason}")
        
        # Create success embed
        embed = discord.Embed(
            title="🔊 User Unmuted",
            color=0xFFC916,
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
        embed.add_field(name="👤 Moderator", value=f"{ctx.author} (on study arc)", inline=True)
        embed.add_field(name="📋 Reason", value=reason, inline=False)
        embed.add_field(
            name="🚨 Appeal Process", 
            value="If you believe this action was taken in error, you may appeal this decision in our appeals server:", 
            inline=False
        )
        embed.set_footer(text="🔥 Game Services Moderation System • Today at " + datetime.utcnow().strftime("%I:%M %p"))
        
        await ctx.send(embed=embed)
        
        # DM the user
        try:
            dm_embed = discord.Embed(
                title="🔊 You Have Been Unmuted",
                description="You have been unmuted from the server",
                color=0xFFC916,
                timestamp=datetime.utcnow()
            )
            dm_embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
            dm_embed.add_field(name="👤 Moderator", value=f"{ctx.author} (on study arc)", inline=True)
            dm_embed.add_field(name="📋 Reason", value=reason, inline=False)
            dm_embed.add_field(
                name="🚨 Appeal Process", 
                value="If you believe this action was taken in error, you may appeal this decision in our appeals server:\n🔗 https://discord.gg/ahharETNNR", 
                inline=False
            )
            dm_embed.set_footer(text="🔥 Game Services Moderation System")
            
            await user.send(embed=dm_embed)
        except discord.Forbidden:
            logger.info(f"Could not DM {user} - DMs disabled")
            
    except Exception as e:
        logger.error(f"Error unmuting user: {e}")
        await ctx.send(f"Error unmuting {user.mention}: {str(e)}")

@bot.command(name="gs.removewarn", aliases=["removewarn", "unwarn"])
async def remove_warn(ctx, action_id: int, *, removal_reason="No reason provided"):
    """Remove a moderation action"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("You don't have permission to remove moderation actions.")
        return
    
    # Remove from database
    removed_action = mod_db.remove_moderation_action(action_id, ctx.author.id, removal_reason)
    
    if not removed_action:
        await ctx.send("No active moderation action found with that ID.")
        return
    
    embed = discord.Embed(
        title="✅ Moderation Action Removed Successfully",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="🆔 Action ID", value=f"#{action_id}", inline=True)
    embed.add_field(name="🏷️ Original Action", value=removed_action['action_type'].title(), inline=True)
    embed.add_field(name="👤 Target User", value=f"<@{removed_action['user_id']}>", inline=True)
    embed.add_field(name="👮 Original Moderator", value=f"<@{removed_action['moderator_id']}>", inline=True)
    embed.add_field(name="🗑️ Removed By", value=f"{ctx.author.mention}", inline=True)
    embed.add_field(name="📊 Database", value="✅ Updated", inline=True)
    embed.add_field(name="📝 Removal Reason", value=removal_reason, inline=False)
    embed.add_field(name="📋 Original Reason", value=removed_action['reason'], inline=False)
    embed.set_footer(text="🔥 Game Services Moderation System")
    
    await ctx.send(embed=embed)
    
    # If it was a mute, remove the timeout
    if removed_action['action_type'] == 'mute':
        try:
            user = ctx.guild.get_member(removed_action['user_id'])
            if user and user.is_timed_out():
                await user.timeout(None, reason=f"Mute removed by {ctx.author}")
        except Exception as e:
            logger.error(f"Error removing timeout: {e}")

@bot.command(name="gs.warns", aliases=["warns"])
async def user_warns(ctx, user: discord.Member = None):
    """Show warning history for a user"""
    if not user:
        user = ctx.author
    
    records = mod_db.get_user_record(user.id, ctx.guild.id)
    warn_records = [r for r in records if r['action_type'] == 'warn']
    
    if not warn_records:
        embed = discord.Embed(
            title="📋 No Warning History",
            description=f"{user.mention} has no warning history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title=f"⚠️ Warning History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    
    recent_warns = []
    for record in warn_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"
        
        recent_warns.append(
            f"**#{record['id']}** Warning - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )
    
    if recent_warns:
        embed.add_field(name="📝 Recent Warnings", 
                       value="\n".join(recent_warns), 
                       inline=False)
    
    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.mutes", aliases=["mutes"])
async def user_mutes(ctx, user: discord.Member = None):
    """Show mute history for a user"""
    if not user:
        user = ctx.author
    
    records = mod_db.get_user_record(user.id, ctx.guild.id)
    mute_records = [r for r in records if r['action_type'] == 'mute']
    
    if not mute_records:
        embed = discord.Embed(
            title="📋 No Mute History",
            description=f"{user.mention} has no mute history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title=f"🔇 Mute History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    
    recent_mutes = []
    for record in mute_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"
        
        recent_mutes.append(
            f"**#{record['id']}** Mute - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )
    
    if recent_mutes:
        embed.add_field(name="📝 Recent Mutes", 
                       value="\n".join(recent_mutes), 
                       inline=False)
    
    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.bans", aliases=["bans"])
async def user_bans(ctx, user: discord.Member = None):
    """Show ban history for a user"""
    if not user:
        user = ctx.author
    
    records = mod_db.get_user_record(user.id, ctx.guild.id)
    ban_records = [r for r in records if r['action_type'] == 'ban']
    
    if not ban_records:
        embed = discord.Embed(
            title="📋 No Ban History",
            description=f"{user.mention} has no ban history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title=f"🔨 Ban History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    
    recent_bans = []
    for record in ban_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"
        
        recent_bans.append(
            f"**#{record['id']}** Ban - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )
    
    if recent_bans:
        embed.add_field(name="📝 Recent Bans", 
                       value="\n".join(recent_bans), 
                       inline=False)
    
    embed.set_footer(text="🔥 Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.kicks", aliases=["kicks"])
async def user_kicks(ctx, user: discord.Member = None):
    """Show kick history for a user"""
    if not user:
        user = ctx.author
    
    records = mod_db.get_user_record(user.id, ctx.guild.id)
    kick_records = [r for r in records if r['action_type'] == 'kick']
    
    if not kick_records:
        embed = discord.Embed(
            title="📋 No Kick History",
            description=f"{user.mention} has no kick history.",
            color=0x00FF00
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title=f"👢 Kick History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    
    recent_kicks = []
    for record in kick_records[:10]:
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        
        recent_kicks.append(
            f"**#{record['id']}** Kick - {created_at}\n"
            f"By: <@{moderator_id}>\n"
            f"Reason: {reason}\n"
        )
    
    if recent_kicks:
        embed.add_field(name="📝 Recent Kicks", 
                       value="\n".join(recent_kicks), 
                       inline=False)
    
    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.history", aliases=["history"])
async def user_full_history(ctx, user: discord.Member = None):
    """Show complete moderation history for a user"""
    if not user:
        user = ctx.author
    
    # Get user's record
    records = mod_db.get_user_record(user.id, ctx.guild.id)
    
    if not records:
        embed = discord.Embed(
            title="📋 Clean Record",
            description=f"{user.mention} has no moderation history.",
            color=0xFFC916
        )
        embed.set_footer(text="🔥 Game Services Moderation System")
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title=f"📋 Complete Moderation History for {user.display_name}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    
    # Count actions
    warns = sum(1 for r in records if r['action_type'] == 'warn')
    mutes = sum(1 for r in records if r['action_type'] == 'mute')
    bans = sum(1 for r in records if r['action_type'] == 'ban')
    kicks = sum(1 for r in records if r['action_type'] == 'kick')
    
    embed.add_field(name="📊 Summary", 
                   value=f"Warnings: {warns}\nMutes: {mutes}\nBans: {bans}\nKicks: {kicks}", 
                   inline=True)
    
    # Show recent actions (last 5)
    recent_actions = []
    for record in records[:5]:
        action_type = record['action_type'].title()
        created_at = record['created_at'].strftime('%m/%d/%Y %H:%M')
        moderator_id = record['moderator_id']
        reason = record['reason'][:50] + "..." if len(record['reason']) > 50 else record['reason']
        status = "❌ Removed" if not record['is_active'] else "✅ Active"
        
        recent_actions.append(
            f"**#{record['id']}** {action_type} - {created_at}\n"
            f"By: <@{moderator_id}> | {status}\n"
            f"Reason: {reason}\n"
        )
    
    if recent_actions:
        embed.add_field(name="📝 Recent Actions", 
                       value="\n".join(recent_actions), 
                       inline=False)
    
    embed.set_footer(text="🔥 Game Services Moderation System")
    await ctx.send(embed=embed)

@bot.command(name="gs.report", aliases=["report"])
async def report_user(ctx, user: discord.Member, *, reason="No reason provided"):
    """Report a user to moderators"""
    # Prevent self-reporting
    if user == ctx.author:
        await ctx.send("❌ You cannot report yourself.")
        return
    
    # Prevent reporting bots
    if user.bot:
        await ctx.send("❌ You cannot report bots.")
        return
    
    # Get the report channel
    report_channel = bot.get_channel(REPORT_CHANNEL_ID)
    if not report_channel:
        await ctx.send("❌ Report channel not found. Please contact an administrator.")
        return
    
    # Create report embed
    report_embed = discord.Embed(
        title="🚨 User Report Alert",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    report_embed.add_field(name="🎯 Reported User", value=f"{user.mention} ({user})\nID: {user.id}", inline=False)
    report_embed.add_field(name="👤 Reporter", value=f"{ctx.author.mention} ({ctx.author})\nID: {ctx.author.id}", inline=False)
    report_embed.add_field(name="📍 Channel", value=f"{ctx.channel.mention} ({ctx.channel.name})", inline=True)
    report_embed.add_field(name="🏠 Server", value=f"{ctx.guild.name}", inline=True)
    report_embed.add_field(name="📋 Reason", value=reason, inline=False)
    
    # Add user info
    now = datetime.utcnow().replace(tzinfo=user.created_at.tzinfo)
    account_age = (now - user.created_at).days
    server_join = (now - user.joined_at).days if user.joined_at else "Unknown"
    report_embed.add_field(name="📊 User Info", 
                          value=f"Account Age: {account_age} days\nServer Member: {server_join} days", 
                          inline=True)
    
    report_embed.set_thumbnail(url=user.display_avatar.url)
    report_embed.set_footer(text=f"🔥 Game Services Report System • Report ID: {ctx.message.id}")
    
    # Create confirmation embed with warning
    confirm_embed = discord.Embed(
        title="🚨 Confirm Report Submission",
        description=f"You are about to report {user.mention} to the moderation team.",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    confirm_embed.add_field(name="📋 Reason", value=reason, inline=False)
    confirm_embed.add_field(name="⚠️ **WARNING**", 
                           value="**FALSE REPORTS WILL GET YOU MUTED**\nOnly submit this report if you have a legitimate concern.", 
                           inline=False)
    confirm_embed.add_field(name="❓ Are you sure?", 
                           value="Click Submit Report to send this to staff, or Cancel to dismiss.", 
                           inline=False)
    confirm_embed.set_footer(text="🔥 Game Services Report System")
    
    # Create view with confirmation buttons
    view = ReportConfirmationView(user, ctx.author, reason, report_channel, report_embed)
    await ctx.send(embed=confirm_embed, view=view)

# Invite tracking commands
@bot.command(name="invites", aliases=["inv", "gs.invites"])
async def show_invites(ctx, user: discord.Member = None):
    """Show invite statistics for a user"""
    target_user = user or ctx.author
    user_id = target_user.id
    
    if user_id not in user_invites:
        user_invites[user_id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}
    
    data = user_invites[user_id]
    total = data['invites'] + data['bonus'] - data['fake'] - data['rejoins']
    
    embed = discord.Embed(
        title="📊 Invite Statistics",
        description=f"Invite data for {target_user.mention}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    
    embed.add_field(name="✅ Valid Invites", value=str(data['invites']), inline=True)
    embed.add_field(name="🚫 Fake Invites", value=str(data['fake']), inline=True)
    embed.add_field(name="🔄 Rejoins", value=str(data['rejoins']), inline=True)
    embed.add_field(name="🎁 Bonus Invites", value=str(data['bonus']), inline=True)
    embed.add_field(name="📈 Total Score", value=str(total), inline=True)
    embed.add_field(name="👤 User", value=f"{target_user} ({target_user.id})", inline=False)
    
    embed.set_thumbnail(url=target_user.display_avatar.url)
    embed.set_footer(text="🔥 Game Services Invite System")
    
    await ctx.send(embed=embed)

@bot.command(name="addinvite", aliases=["addinv"])
async def add_invite(ctx, user: discord.Member, amount: int = 1):
    """Add bonus invites to a user (Moderators only)"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("❌ You don't have permission to manage invites.")
        return
    
    if user.id not in user_invites:
        user_invites[user.id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}
    
    user_invites[user.id]['bonus'] += amount
    
    embed = discord.Embed(
        title="✅ Bonus Invites Added",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="👤 User", value=user.mention, inline=True)
    embed.add_field(name="🎁 Added", value=f"+{amount} bonus invites", inline=True)
    embed.add_field(name="👮 Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="📊 New Bonus Total", value=str(user_invites[user.id]['bonus']), inline=False)
    embed.set_footer(text="🔥 Game Services Invite System")
    
    await ctx.send(embed=embed)

@bot.command(name="removeinvite", aliases=["reminv"])
async def remove_invite(ctx, user: discord.Member, amount: int = 1):
    """Remove bonus invites from a user (Moderators only)"""
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send("❌ You don't have permission to manage invites.")
        return
    
    if user.id not in user_invites:
        user_invites[user.id] = {'invites': 0, 'fake': 0, 'rejoins': 0, 'bonus': 0}
    
    user_invites[user.id]['bonus'] = max(0, user_invites[user.id]['bonus'] - amount)
    
    embed = discord.Embed(
        title="➖ Bonus Invites Removed",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    embed.add_field(name="👤 User", value=user.mention, inline=True)
    embed.add_field(name="🔻 Removed", value=f"-{amount} bonus invites", inline=True)
    embed.add_field(name="👮 Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="📊 New Bonus Total", value=str(user_invites[user.id]['bonus']), inline=False)
    embed.set_footer(text="🔥 Game Services Invite System")
    
    await ctx.send(embed=embed)

@bot.command(name="invtop", aliases=["inviteleaderboard"])
async def invite_leaderboard(ctx):
    """Show top inviters"""
    if not user_invites:
        embed = discord.Embed(
            title="📊 Invite Leaderboard",
            description="No invite data available yet.",
            color=0xFFC916
        )
        await ctx.send(embed=embed)
        return
    
    # Calculate total scores and sort
    leaderboard = []
    for user_id, data in user_invites.items():
        total = data['invites'] + data['bonus'] - data['fake'] - data['rejoins']
        leaderboard.append((user_id, total, data))
    
    leaderboard.sort(key=lambda x: x[1], reverse=True)
    leaderboard = leaderboard[:10]  # Top 10
    
    embed = discord.Embed(
        title="🏆 Invite Leaderboard",
        description="Top 10 inviters in the server",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    
    for i, (user_id, total, data) in enumerate(leaderboard, 1):
        user = bot.get_user(user_id)
        user_name = user.display_name if user else f"User {user_id}"
        
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        
        embed.add_field(
            name=f"{medal} {user_name}",
            value=f"**{total}** total invites\n✅ {data['invites']} • 🚫 {data['fake']} • 🔄 {data['rejoins']} • 🎁 {data['bonus']}",
            inline=False
        )
    
    embed.set_footer(text="🔥 Game Services Invite System")
    await ctx.send(embed=embed)

# Message tracking commands
@bot.command(name="gs.m", aliases=["messages", "msgs"])
async def show_messages(ctx, user: discord.Member = None):
    """Show message statistics for a user"""
    target_user = user or ctx.author
    user_id = target_user.id
    
    if user_id not in user_message_counts:
        user_message_counts[user_id] = {'daily': 0, 'weekly': 0, 'monthly': 0, 'last_message': datetime.utcnow()}
    
    data = user_message_counts[user_id]
    
    embed = discord.Embed(
        title="📊 Message Statistics",
        description=f"Message data for {target_user.mention}",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    
    embed.add_field(name="📅 Daily Messages", value=str(data['daily']), inline=True)
    embed.add_field(name="📄 Weekly Messages", value=str(data['weekly']), inline=True)
    embed.add_field(name="📚 Monthly Messages", value=str(data['monthly']), inline=True)
    
    if data['last_message']:
        last_msg_time = data['last_message']
        time_ago = datetime.utcnow() - last_msg_time
        if time_ago.days > 0:
            last_msg_str = f"{time_ago.days} days ago"
        elif time_ago.seconds > 3600:
            last_msg_str = f"{time_ago.seconds // 3600} hours ago"
        elif time_ago.seconds > 60:
            last_msg_str = f"{time_ago.seconds // 60} minutes ago"
        else:
            last_msg_str = "Just now"
        
        embed.add_field(name="⏰ Last Message", value=last_msg_str, inline=True)
    
    embed.add_field(name="👤 User", value=f"{target_user} ({target_user.id})", inline=False)
    
    embed.set_thumbnail(url=target_user.display_avatar.url)
    embed.set_footer(text="🔥 Game Services Message System")
    
    await ctx.send(embed=embed)

@bot.command(name="msgtop", aliases=["messageleaderboard"])
async def message_leaderboard(ctx, period: str = "daily"):
    """Show top message senders (daily/weekly/monthly)"""
    if period.lower() not in ['daily', 'weekly', 'monthly']:
        await ctx.send("❌ Please specify: `daily`, `weekly`, or `monthly`")
        return
    
    if not user_message_counts:
        embed = discord.Embed(
            title=f"📊 {period.title()} Message Leaderboard",
            description="No message data available yet.",
            color=0xFFC916
        )
        await ctx.send(embed=embed)
        return
    
    # Sort by the specified period
    leaderboard = []
    for user_id, data in user_message_counts.items():
        count = data[period.lower()]
        if count > 0:
            leaderboard.append((user_id, count))
    
    leaderboard.sort(key=lambda x: x[1], reverse=True)
    leaderboard = leaderboard[:10]  # Top 10
    
    embed = discord.Embed(
        title=f"🏆 {period.title()} Message Leaderboard",
        description=f"Top 10 message senders ({period.lower()})",
        color=0xFFC916,
        timestamp=datetime.utcnow()
    )
    
    for i, (user_id, count) in enumerate(leaderboard, 1):
        user = bot.get_user(user_id)
        user_name = user.display_name if user else f"User {user_id}"
        
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        
        embed.add_field(
            name=f"{medal} {user_name}",
            value=f"**{count}** messages",
            inline=True
        )
    
    embed.set_footer(text="🔥 Game Services Message System")
    await ctx.send(embed=embed)

class DiscordBot:
    def __init__(self):
        self.bot = bot
    
    async def start(self, token):
        await self.bot.start(token)
    
    async def close(self):
        await self.bot.close()