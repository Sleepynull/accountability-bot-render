import discord
from discord.ext import commands, tasks
from discord import app_commands
import os
from dotenv import load_dotenv
import database as db
import io
import matplotlib
import datetime
import pytz
import config  # Import server configuration
matplotlib.use('Agg')  # Non-GUI backend
import matplotlib.pyplot as plt

# Load environment variables
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')

# Bot setup
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix='!', intents=intents)

# Server access check function
def is_server_allowed(guild_id: int = None) -> bool:
    """Check if command can be executed in this server/DM."""
    # Handle DMs
    if guild_id is None:
        return config.ALLOW_DMS
    
    # Handle server whitelist
    if config.SERVER_MODE == "whitelist":
        return guild_id in config.ALLOWED_SERVERS
    
    # Global mode - all servers allowed
    return True

# Global interaction check for all commands
@bot.tree.interaction_check
async def interaction_check(interaction: discord.Interaction) -> bool:
    """Check if interaction is allowed before processing any command."""
    guild_id = interaction.guild_id if interaction.guild else None
    if not is_server_allowed(guild_id):
        await interaction.response.send_message(
            "❌ This bot is not configured to work in this server or in DMs.\nContact the bot owner if you believe this is a mistake.",
            ephemeral=True
        )
        return False
    return True

# Helper function to post notifications to designated channels
async def post_to_channel(guild: discord.Guild, channel_name: str, embed: discord.Embed) -> bool:
    """Post an embed to a designated notification channel."""
    if not channel_name or not guild:
        print(f"[CHANNEL] Skipped: channel_name={channel_name}, guild={guild}")
        return False
    
    # Search for channel by name (case-insensitive)
    channel = discord.utils.get(guild.text_channels, name=channel_name.lower())
    
    if channel:
        try:
            await channel.send(embed=embed)
            print(f"[CHANNEL] Posted to #{channel_name} in {guild.name}")
            return True
        except discord.Forbidden:
            print(f"[CHANNEL] Missing permissions to post in #{channel_name}")
        except Exception as e:
            print(f"[CHANNEL] Error posting to #{channel_name}: {e}")
    else:
        print(f"[CHANNEL] Channel '#{channel_name}' not found in {guild.name}. Available channels: {[c.name for c in guild.text_channels]}")
    
    return False

# Autocomplete callback functions
async def consequence_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for consequence names."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        return []
    
    consequences = await db.get_consequences(interaction.user.id)
    return [
        app_commands.Choice(name=p['title'], value=p['title'])
        for p in consequences if current.lower() in p['title'].lower()
    ][:25]  # Discord limits to 25 choices

async def reward_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for reward names (for partners)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        return []
    
    rewards = await db.get_rewards(interaction.user.id)
    return [
        app_commands.Choice(name=r['title'], value=r['title'])
        for r in rewards if current.lower() in r['title'].lower()
    ][:25]

async def reward_claim_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for reward names (for members claiming rewards)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'member':
        return []
    
    # Get all partners
    partners = await db.get_partners(interaction.user.id)
    if not partners:
        return []
    
    # Collect all rewards from all partners
    all_rewards = []
    for partner in partners:
        rewards = await db.get_rewards(partner['user_id'])
        all_rewards.extend(rewards)
    
    # Return autocomplete choices with cost displayed
    return [
        app_commands.Choice(
            name=f"{r['title']} ({r['point_cost']} points)",
            value=r['title']
        )
        for r in all_rewards if current.lower() in r['title'].lower()
    ][:25]

async def task_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for task names (requires member to be selected first)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        return []
    
    # Get member from the current interaction namespace
    # This only works if member parameter comes before task in command definition
    try:
        member = interaction.namespace.member
        if not member:
            return []
        
        tasks = await db.get_tasks(member.id, active_only=True)
        return [
            app_commands.Choice(name=t['title'], value=t['title'])
            for t in tasks if current.lower() in t['title'].lower()
        ][:25]
    except:
        return []

async def pending_task_completion_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for pending task completions."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        return []
    
    pending_items = await db.get_pending_task_completions_for_autocomplete(interaction.user.id)
    return [
        app_commands.Choice(
            name=f"{item['title']} - {item['member_name']} (#{item['id']})",
            value=str(item['id'])
        )
        for item in pending_items if current.lower() in item['title'].lower() or current in str(item['id'])
    ][:25]

async def pending_consequence_assignment_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Autocomplete for pending consequence assignments."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        print(f"[AUTOCOMPLETE] User {interaction.user.id} not partner or doesn't exist")
        return []
    
    pending_items = await db.get_pending_consequence_assignments_for_autocomplete(interaction.user.id)
    print(f"[AUTOCOMPLETE] Found {len(pending_items)} pending consequence assignments for partner {interaction.user.id}")
    print(f"[AUTOCOMPLETE] Items: {pending_items}")
    return [
        app_commands.Choice(
            name=f"{item['title']} - {item['member_name']} (#{item['id']})",
            value=str(item['id'])
        )
        for item in pending_items if current.lower() in item['title'].lower() or current in str(item['id'])
    ][:25]

@tasks.loop(minutes=5)
async def check_deadlines():
    """Check for expired tasks and consequences, deduct points."""
    # Check expired tasks
    expired_tasks = await db.get_expired_tasks()
    
    for task in expired_tasks:
        # Deduct points
        points_to_deduct = task['point_value']
        new_total = await db.update_points(task['member_id'], -points_to_deduct)
        
        # Check if task has linked consequence and auto-assign it
        consequence_id = task.get('auto_consequence_id')
        consequence_assigned = False
        assignment_id = None
        consequence_title = None
        if consequence_id:
            # If consequence_id is -1, assign a random consequence
            if consequence_id == -1:
                random_consequence = await db.get_random_consequence(task['partner_id'])
                if random_consequence:
                    consequence_id = random_consequence['id']
                    consequence_title = random_consequence['title']
                else:
                    consequence_id = None  # No consequences available
            
            if consequence_id and consequence_id != -1:
                deadline = datetime.datetime.now() + datetime.timedelta(hours=24)
                assignment_id = await db.assign_consequence(
                    task['member_id'], 
                    task['partner_id'], 
                    consequence_id, 
                    f"Auto-assigned for missing task: {task['title']}", 
                    deadline, 
                    10
                )
                consequence_assigned = True
        
        # Check point thresholds
        thresholds = await db.check_point_thresholds(task['member_id'], new_total)
        for threshold in thresholds:
            deadline = datetime.datetime.now() + datetime.timedelta(hours=24)
            await db.assign_consequence(
                task['member_id'],
                threshold['partner_id'],
                threshold['consequence_id'],
                f"Auto-assigned for dropping below {threshold['threshold_points']} points",
                deadline,
                10
            )
            await db.mark_threshold_triggered(threshold['id'])
        
        # Only deactivate one-time tasks (not daily/weekly/custom)
        # Recurring tasks stay active and will reset when completion is approved
        frequency = task.get('frequency', 'daily')
        if frequency not in ('daily', 'weekly', 'custom'):
            await db.deactivate_expired_task(task['id'])
        
        # Notify member
        try:
            member_user = await bot.fetch_user(task['member_id'])
            embed = discord.Embed(
                title="⏰ Task Deadline Missed",
                description=f"You missed the deadline for: **{task['title']}**",
                color=discord.Color.red()
            )
            embed.add_field(name="Points Deducted", value=str(points_to_deduct), inline=True)
            embed.add_field(name="New Total", value=str(new_total), inline=True)
            if consequence_assigned:
                consequence_text = f"Assignment ID: {assignment_id}\nDeadline: 24 hours"
                if consequence_title:
                    consequence_text = f"**{consequence_title}**\n" + consequence_text
                embed.add_field(name="⚠️ Consequence Auto-Assigned", value=consequence_text, inline=False)
            await member_user.send(embed=embed)
        except:
            pass
        
        # Notify partner
        try:
            partner_user = await bot.fetch_user(task['partner_id'])
            embed = discord.Embed(
                title="⏰ Task Deadline Expired",
                description=f"Task **{task['title']}** expired without completion.",
                color=discord.Color.orange()
            )
            embed.add_field(name="Member ID", value=str(task['member_id']), inline=True)
            embed.add_field(name="Points Deducted", value=str(points_to_deduct), inline=True)
            if consequence_assigned:
                embed.add_field(name="Consequence Auto-Assigned", value=f"Assignment ID: {assignment_id}", inline=True)
            await partner_user.send(embed=embed)
        except:
            pass
    
    # Check expired consequences
    expired_consequences = await db.get_expired_consequences()
    
    for consequence in expired_consequences:
        # Double the penalty and deduct points
        penalty = consequence['point_penalty']
        doubled_penalty = penalty * 2
        new_total = await db.update_points(consequence['member_id'], -doubled_penalty)
        
        # Mark as expired and double penalty
        await db.expire_consequence(consequence['id'], double_penalty=True)
        
        # Notify member
        try:
            member_user = await bot.fetch_user(consequence['member_id'])
            embed = discord.Embed(
                title="⏰ Consequence Deadline Missed",
                description=f"You missed the deadline for consequence assignment #{consequence['id']}",
                color=discord.Color.dark_red()
            )
            embed.add_field(name="Penalty Doubled", value=f"-{doubled_penalty} points (was -{penalty})", inline=True)
            embed.add_field(name="New Total", value=str(new_total), inline=True)
            embed.set_footer(text="You can still submit proof - approval will refund the penalty")
            await member_user.send(embed=embed)
        except:
            pass
        
        # Notify partner
        try:
            partner_user = await bot.fetch_user(consequence['partner_id'])
            embed = discord.Embed(
                title="⏰ Consequence Deadline Expired",
                description=f"Consequence assignment #{consequence['id']} expired without proof.",
                color=discord.Color.orange()
            )
            embed.add_field(name="Member ID", value=str(consequence['member_id']), inline=True)
            embed.add_field(name="Penalty Doubled", value=f"-{doubled_penalty} points", inline=True)
            await partner_user.send(embed=embed)
        except:
            pass

@tasks.loop(minutes=5)
async def check_recurring_tasks():
    """Check for completed recurring tasks that need to be reset."""
    tasks_to_reset = await db.get_tasks_to_reset()
    
    for task in tasks_to_reset:
        await db.reset_recurring_task(task['id'])
        
        # Notify member about reset task
        try:
            member_user = await bot.fetch_user(task['member_id'])
            embed = discord.Embed(
                title="🔄 Task Reset",
                description=f"Your recurring task **{task['title']}** has been reset and is ready again!",
                color=discord.Color.blue()
            )
            embed.add_field(name="Frequency", value=task['frequency'].capitalize(), inline=True)
            embed.add_field(name="Points", value=str(task['point_value']), inline=True)
            
            # Show next occurrence if available
            next_occur = task.get('next_occurrence')
            if next_occur:
                next_dt = datetime.datetime.fromisoformat(next_occur)
                embed.add_field(name="Available Until", value=f"<t:{int(next_dt.timestamp())}:R>", inline=False)
            
            await member_user.send(embed=embed)
        except:
            pass

@tasks.loop(minutes=15)
async def send_reminders():
    """Send reminders for tasks and consequences based on reminder intervals."""
    # Check tasks needing reminders
    tasks_to_remind = await db.get_tasks_needing_reminders()
    
    for task in tasks_to_remind:
        try:
            member_user = await bot.fetch_user(task['member_id'])
            deadline_dt = datetime.datetime.fromisoformat(task['deadline'])
            time_remaining = deadline_dt - datetime.datetime.now()
            hours_remaining = int(time_remaining.total_seconds() / 3600)
            
            embed = discord.Embed(
                title="⏰ Task Reminder",
                description=f"Don't forget about your task: **{task['title']}**",
                color=discord.Color.blue()
            )
            embed.add_field(name="Description", value=task['description'], inline=False)
            embed.add_field(name="Points", value=str(task['point_value']), inline=True)
            embed.add_field(name="Time Remaining", value=f"~{hours_remaining} hours", inline=True)
            embed.add_field(name="Deadline", value=f"<t:{int(deadline_dt.timestamp())}:R>", inline=False)
            embed.set_footer(text=f"Task ID: {task['id']} | Reminders every {task['reminder_interval_hours']}h")
            
            await member_user.send(embed=embed)
            await db.update_task_reminder_sent(task['id'])
        except Exception as e:
            print(f"[REMINDER] Failed to send task reminder for task {task['id']}: {e}")
    
    # Check consequences needing reminders
    consequences_to_remind = await db.get_consequences_needing_reminders()
    
    for consequence in consequences_to_remind:
        try:
            member_user = await bot.fetch_user(consequence['member_id'])
            deadline_dt = datetime.datetime.fromisoformat(consequence['deadline'])
            time_remaining = deadline_dt - datetime.datetime.now()
            hours_remaining = int(time_remaining.total_seconds() / 3600)
            
            embed = discord.Embed(
                title="⚠️ Consequence Reminder",
                description=f"Don't forget about your consequence: **{consequence['title']}**",
                color=discord.Color.red()
            )
            embed.add_field(name="Description", value=consequence['description'], inline=False)
            embed.add_field(name="Penalty", value=f"{consequence['point_penalty']} points", inline=True)
            embed.add_field(name="Time Remaining", value=f"~{hours_remaining} hours", inline=True)
            embed.add_field(name="Deadline", value=f"<t:{int(deadline_dt.timestamp())}:R>", inline=False)
            if consequence.get('reason'):
                embed.add_field(name="Reason", value=consequence['reason'], inline=False)
            embed.set_footer(text=f"Assignment ID: {consequence['id']} | Reminders every {consequence['reminder_interval_hours']}h")
            
            await member_user.send(embed=embed)
            await db.update_consequence_reminder_sent(consequence['id'])
        except Exception as e:
            print(f"[REMINDER] Failed to send consequence reminder for assignment {consequence['id']}: {e}")

@bot.event
async def on_ready():
    """Initialize bot when ready."""
    await db.init_db()
    check_deadlines.start()  # Start deadline checker
    check_recurring_tasks.start()  # Start recurring task reset checker
    send_reminders.start()  # Start reminder sender
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} command(s)")
    except Exception as e:
        print(f"Failed to sync commands: {e}")
    print(f'{bot.user} is now online!')
    
    # Print server configuration status
    if config.SERVER_MODE == "whitelist":
        if config.ALLOWED_SERVERS:
            print(f"Server whitelist mode: {len(config.ALLOWED_SERVERS)} server(s) allowed")
        else:
            print("⚠️ WARNING: Server whitelist mode is enabled but no servers are configured!")
    else:
        print("Global mode: Bot will work in all servers")

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """Global error handler for app commands."""
    # Check if error is due to server restriction
    guild_id = interaction.guild_id if interaction.guild else None
    if not is_server_allowed(guild_id):
        try:
            await interaction.response.send_message(
                "❌ This bot is not configured to work in this server or in DMs.",
                ephemeral=True
            )
        except:
            pass
        return
    
    # Handle other errors
    if isinstance(error, app_commands.CommandOnCooldown):
        await interaction.response.send_message(
            f"⏱️ This command is on cooldown. Try again in {error.retry_after:.1f}s",
            ephemeral=True
        )
    elif isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "❌ You don't have permission to use this command.",
            ephemeral=True
        )
    else:
        # Log other errors
        print(f"Command error: {error}")

# ============ REGISTRATION COMMANDS ============

@bot.tree.command(name="register", description="Register as a partner or member")
@app_commands.describe(role="Your role: partner or member")
@app_commands.choices(role=[
    app_commands.Choice(name="Partner", value="partner"),
    app_commands.Choice(name="Member", value="member")
])
async def register(interaction: discord.Interaction, role: app_commands.Choice[str]):
    """Register a user with their role."""
    # Defer response to prevent timeout
    await interaction.response.defer(ephemeral=True)
    
    success = await db.register_user(interaction.user.id, str(interaction.user), role.value)
    if success:
        # Try to assign Discord role
        role_assigned = False
        if interaction.guild:  # Only works if command is used in a server
            try:
                # Look for a role named "Partner" or "Member" (case-insensitive)
                discord_role = discord.utils.get(
                    interaction.guild.roles,
                    name=role.value.capitalize()
                )
                
                # Only assign if role exists and user doesn't already have it
                if discord_role and discord_role not in interaction.user.roles:
                    await interaction.user.add_roles(discord_role)
                    role_assigned = True
                elif discord_role:
                    # User already has the role
                    role_assigned = True
            except discord.Forbidden:
                pass  # Bot doesn't have permission to manage roles
            except Exception:
                pass  # Other error, just continue
        
        response = f"✅ You've been registered as a **{role.value}**!"
        if role_assigned:
            response += f"\n🏷️ Discord role assigned!"
        elif interaction.guild and not role_assigned:
            response += f"\n⚠️ Note: Create a '{role.value.capitalize()}' role in server settings for automatic role assignment."
        
        await interaction.followup.send(response, ephemeral=True)
    else:
        await interaction.followup.send(
            "❌ You're already registered!",
            ephemeral=True
        )

@bot.tree.command(name="link", description="Link a partner with a member")
@app_commands.describe(member="The member user to link")
async def link(interaction: discord.Interaction, member: discord.Member):
    """Create a relationship between partner and member."""
    # Verify partner role
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can link with members!",
            ephemeral=True
        )
        return
    
    # Verify member role
    member_user = await db.get_user(member.id)
    if not member_user or member_user['role'] != 'member':
        await interaction.response.send_message(
            f"❌ {member.mention} is not registered as a member!",
            ephemeral=True
        )
        return
    
    # Create relationship
    success = await db.create_relationship(interaction.user.id, member.id)
    if success:
        await interaction.response.send_message(
            f"✅ Successfully linked with {member.mention}!",
            ephemeral=False
        )
    else:
        await interaction.response.send_message(
            "❌ This relationship already exists!",
            ephemeral=True
        )

# ============ TASK COMMANDS ============

@bot.tree.command(name="task_add", description="Add a new task for a member")
@app_commands.describe(
    member="The member to assign the task to",
    title="Task title",
    description="Task description",
    frequency="How often the task recurs",
    points="Points earned on completion (default: 10)",
    deadline_hours="Hours until deadline (optional, e.g., 24 for 1 day)",
    deadline_datetime="Specific deadline (YYYY-MM-DD HH:MM format, e.g., 2026-02-05 15:30)",
    deadline_time="Daily deadline time only (HH:MM format, e.g., 09:00 for 9 AM daily)",
    auto_consequence="Assign random consequence if deadline missed (default: False)",
    recurring="Enable auto-reset after completion",
    days_of_week="Days for weekly tasks: Mon,Wed,Fri (use Mon/Tue/Wed/Thu/Fri/Sat/Sun)",
    time_of_day="Time in HH:MM format (24hr, e.g., 14:30 for 2:30 PM)",
    interval_hours="For custom: hours between occurrences",
    reminder_hours="Send reminders every X hours (optional, e.g., 12 for twice daily)"
)
@app_commands.choices(frequency=[
    app_commands.Choice(name="Daily", value="daily"),
    app_commands.Choice(name="Weekly", value="weekly"),
    app_commands.Choice(name="Custom Interval", value="custom")
])
async def task_add(
    interaction: discord.Interaction,
    member: discord.Member,
    title: str,
    description: str,
    frequency: app_commands.Choice[str],
    points: int = 10,
    deadline_hours: int = None,
    deadline_datetime: str = None,
    deadline_time: str = None,
    auto_consequence: bool = False,
    recurring: bool = False,
    days_of_week: str = None,
    time_of_day: str = None,
    interval_hours: int = None,
    reminder_hours: int = None
):
    """Add a new task (partner only)."""
    # Verify partner
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can create tasks!",
            ephemeral=True
        )
        return
    
    # Verify relationship
    members = await db.get_members(interaction.user.id)
    if not any(s['user_id'] == member.id for s in members):
        await interaction.response.send_message(
            f"❌ {member.mention} is not linked to you!",
            ephemeral=True
        )
        return
    
    # Process days of week if provided
    days_of_week_str = None
    if days_of_week and frequency.value == 'weekly':
        # Convert day names to weekday numbers
        day_map = {'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}
        day_list = [d.strip().lower()[:3] for d in days_of_week.split(',')]
        day_numbers = [str(day_map[d]) for d in day_list if d in day_map]
        if day_numbers:
            days_of_week_str = ','.join(day_numbers)
    
    # Get both timezones
    partner_timezone = await db.get_user_timezone(interaction.user.id)
    member_timezone = await db.get_user_timezone(member.id)
    partner_tz = pytz.timezone(partner_timezone)
    member_tz = pytz.timezone(member_timezone)
    
    # Calculate deadline - prioritize specific datetime > time-only > hours
    deadline = None
    if deadline_datetime:
        try:
            # Parse datetime and localize to partner's timezone, then convert to member's
            naive_dt = datetime.datetime.strptime(deadline_datetime, "%Y-%m-%d %H:%M")
            deadline = partner_tz.localize(naive_dt)
            # Convert to member's timezone (keeps the same absolute moment in time)
            deadline = deadline.astimezone(member_tz)
        except ValueError:
            await interaction.response.send_message(
                f"❌ Invalid datetime format! Use: YYYY-MM-DD HH:MM (e.g., 2026-02-05 15:30)\nYour timezone: {partner_timezone}",
                ephemeral=True
            )
            return
    elif deadline_time:
        # Parse time in partner's timezone and convert to member's
        try:
            time_parts = deadline_time.split(':')
            hour = int(time_parts[0])
            minute = int(time_parts[1])
            
            # Get current time in partner's timezone
            now = datetime.datetime.now(partner_tz)
            deadline = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            
            # If time has already passed today in partner's timezone, set for tomorrow
            if deadline <= now:
                deadline = deadline + datetime.timedelta(days=1)
            
            # Convert to member's timezone
            deadline = deadline.astimezone(member_tz)
        except (ValueError, IndexError):
            await interaction.response.send_message(
                f"❌ Invalid time format! Use: HH:MM (e.g., 09:00 for 9 AM)\nYour timezone: {partner_timezone}",
                ephemeral=True
            )
            return
    elif deadline_hours:
        # Calculate based on current time (timezone-independent for relative deadlines)
        now = datetime.datetime.now(member_tz)
        deadline = now + datetime.timedelta(hours=deadline_hours)
    
    # Handle auto-consequence setup
    auto_consequence_id = None
    if auto_consequence and deadline:
        # Check if partner has any consequences
        consequences = await db.get_consequences(interaction.user.id)
        if not consequences:
            await interaction.response.send_message(
                "❌ Auto-penalize enabled but you have no consequences created! Create one first with /consequence_create",
                ephemeral=True
            )
            return
        # We'll store a flag to assign random consequence on deadline miss
        auto_consequence_id = -1  # Special flag for random consequence
    
    # Create task
    task_id = await db.create_task(
        member.id,
        interaction.user.id,
        title,
        description,
        frequency.value,
        points,
        deadline,
        recurring,
        interval_hours,
        days_of_week_str,
        time_of_day,
        auto_consequence_id,
        deadline_time,  # Store the deadline_time for automatic reset on approval
        reminder_hours  # Reminder interval in hours
    )
    
    embed = discord.Embed(
        title="📋 New Task Created",
        description=f"Task assigned to {member.mention}",
        color=discord.Color.green()
    )
    embed.add_field(name="Title", value=title, inline=False)
    embed.add_field(name="Description", value=description, inline=False)
    embed.add_field(name="Frequency", value=frequency.value.capitalize(), inline=True)
    embed.add_field(name="Points", value=str(points), inline=True)
    
    if auto_consequence:
        embed.add_field(name="⚠️ Auto-Consequence", value="Random consequence on deadline miss", inline=False)
    
    # Show recurrence info
    if recurring:
        recur_info = "🔄 **Auto-Reset Enabled**\n"
        if frequency.value == 'weekly' and days_of_week_str:
            day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
            days = [day_names[int(d)] for d in days_of_week_str.split(',')]
            recur_info += f"Days: {', '.join(days)}"
        elif frequency.value == 'custom' and interval_hours:
            recur_info += f"Every {interval_hours} hours"
        elif frequency.value == 'daily':
            recur_info += "Resets daily"
        
        if time_of_day:
            recur_info += f" at {time_of_day}"
        
        embed.add_field(name="Recurrence", value=recur_info, inline=False)
    
    if deadline:
        embed.add_field(name="Deadline", value=f"<t:{int(deadline.timestamp())}:R>", inline=False)
    embed.set_footer(text=f"Task ID: {task_id}")
    
    await interaction.response.send_message(embed=embed)
    
    # Post to task channel if configured
    if config.TASK_CHANNEL_NAME and interaction.guild:
        await post_to_channel(interaction.guild, config.TASK_CHANNEL_NAME, embed)
    
    # Notify member via DM
    try:
        deadline_text = f"\n⏰ **Deadline:** <t:{int(deadline.timestamp())}:R>" if deadline else ""
        await member.send(f"📋 **New task assigned by {interaction.user.display_name}!**\n\n**{title}**\n{description}\n\nFrequency: {frequency.value} | Points: {points}{deadline_text}")
    except:
        pass  # User has DMs disabled

@bot.tree.command(name="tasks", description="View your tasks or a member's tasks")
@app_commands.describe(member="View tasks for this member (partners only)")
async def tasks(interaction: discord.Interaction, member: discord.Member = None):
    """View tasks."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    # Determine whose tasks to show
    if member:
        # Partner viewing member's tasks
        if user['role'] != 'partner':
            await interaction.response.send_message(
                "❌ Only partners can view others' tasks!",
                ephemeral=True
            )
            return
        
        members = await db.get_members(interaction.user.id)
        if not any(s['user_id'] == member.id for s in members):
            await interaction.response.send_message(
                f"❌ {member.mention} is not linked to you!",
                ephemeral=True
            )
            return
        
        target_id = member.id
        target_name = member.display_name
    else:
        # User viewing own tasks
        if user['role'] == 'partner':
            await interaction.response.send_message(
                "❌ Specify a member to view their tasks!",
                ephemeral=True
            )
            return
        target_id = interaction.user.id
        target_name = "Your"
    
    # Get tasks
    tasks_list = await db.get_tasks(target_id)
    
    if not tasks_list:
        await interaction.response.send_message(
            f"{target_name} tasks list is empty!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title=f"📋 {target_name} Active Tasks",
        color=discord.Color.blue()
    )
    
    for task in tasks_list:
        value = f"{task['description']}\n**Frequency:** {task['frequency'].capitalize()}\n**Points:** {task['point_value']}"
        
        # Add recurrence info if enabled
        if task.get('recurrence_enabled'):
            recur_parts = []
            if task['frequency'] == 'weekly' and task.get('days_of_week'):
                day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
                days = [day_names[int(d)] for d in task['days_of_week'].split(',')]
                recur_parts.append(f"Days: {', '.join(days)}")
            elif task['frequency'] == 'custom' and task.get('recurrence_interval_hours'):
                recur_parts.append(f"Every {task['recurrence_interval_hours']}h")
            
            if task.get('time_of_day'):
                recur_parts.append(f"at {task['time_of_day']}")
            
            if recur_parts:
                value += f"\n🔄 {' '.join(recur_parts)}"
        
        # Add deadline if exists
        if task.get('deadline'):
            deadline_dt = datetime.datetime.fromisoformat(task['deadline'])
            value += f"\n⏰ Deadline: <t:{int(deadline_dt.timestamp())}:R>"
        
        embed.add_field(
            name=f"{task['id']}. {task['title']}",
            value=value,
            inline=False
        )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="task_complete", description="Submit a task completion with proof")
@app_commands.describe(
    task_id="The ID of the task to complete",
    proof="Image proof of task completion (required for members)"
)
async def task_complete(interaction: discord.Interaction, task_id: int, proof: discord.Attachment = None):
    """Submit task completion for approval (members must provide proof)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'member':
        await interaction.response.send_message(
            "❌ Only members can complete tasks!",
            ephemeral=True
        )
        return
    
    # Require proof for members
    if not proof:
        await interaction.response.send_message(
            "❌ You must attach image proof to complete this task!\nUse: `/task_complete task_id:<id> proof:<attach image>`",
            ephemeral=True
        )
        return
    
    # Validate it's an image
    if not proof.content_type or not proof.content_type.startswith('image/'):
        await interaction.response.send_message(
            "❌ Proof must be an image file!",
            ephemeral=True
        )
        return
    
    # Submit for approval
    completion_id = await db.submit_task_completion(task_id, interaction.user.id, proof.url)
    if completion_id is None:
        await interaction.response.send_message(
            "❌ Task not found or already submitted!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="📤 Task Submitted for Approval",
        description="Your task completion has been submitted to your partner for review.",
        color=discord.Color.orange()
    )
    embed.add_field(name="Task ID", value=str(task_id), inline=True)
    embed.add_field(name="Completion ID", value=str(completion_id), inline=True)
    embed.set_image(url=proof.url)
    embed.set_footer(text="You'll be notified when it's approved or rejected")
    
    await interaction.response.send_message(embed=embed)
    
    # Get task title for notification
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute(
            "SELECT title FROM tasks WHERE id = ?",
            (task_id,)
        ) as cursor:
            task_row = await cursor.fetchone()
            task_title = task_row[0] if task_row else "Unknown"
    
    # Notify partner
    partner = await db.get_partner(interaction.user.id)
    if partner:
        try:
            partner_user = await bot.fetch_user(partner['user_id'])
            notif_embed = discord.Embed(
                title="📥 Pending Task Approval",
                description=f"**{interaction.user.display_name}** submitted a task completion.",
                color=discord.Color.blue()
            )
            notif_embed.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
            notif_embed.add_field(name="Completion ID", value=str(completion_id), inline=True)
            notif_embed.set_image(url=proof.url)
            notif_embed.set_footer(text=f"Use /approve {completion_id} or /reject {completion_id}")
            await partner_user.send(embed=notif_embed)
        except:
            pass

@bot.tree.command(name="task_delete", description="Delete a task")
@app_commands.describe(task_id="The ID of the task to delete")
async def task_delete(interaction: discord.Interaction, task_id: int):
    """Delete a task (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can delete tasks!",
            ephemeral=True
        )
        return
    
    success = await db.delete_task(task_id, interaction.user.id)
    if success:
        embed = discord.Embed(
            title="🗑️ Task Deleted",
            description=f"Task #{task_id} has been permanently deleted.",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Task not found or you don't have permission to delete it!",
            ephemeral=True
        )

@bot.tree.command(name="task_reactivate", description="Reactivate an inactive task")
@app_commands.describe(
    task_id="The ID of the task to reactivate",
    deadline_hours="New deadline in hours (optional, default: 24)"
)
async def task_reactivate(
    interaction: discord.Interaction,
    task_id: int,
    deadline_hours: int = 24
):
    """Reactivate an inactive task (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can reactivate tasks!",
            ephemeral=True
        )
        return
    
    # Calculate new deadline
    new_deadline = datetime.datetime.now() + datetime.timedelta(hours=deadline_hours)
    
    success = await db.reactivate_task(task_id, interaction.user.id, new_deadline)
    if success:
        embed = discord.Embed(
            title="✅ Task Reactivated",
            description=f"Task #{task_id} has been reactivated and is now active again.",
            color=discord.Color.green()
        )
        embed.add_field(name="New Deadline", value=f"<t:{int(new_deadline.timestamp())}:R>", inline=True)
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Task not found or you don't have permission to reactivate it!",
            ephemeral=True
        )

@bot.tree.command(name="task_edit", description="Edit an existing task")
@app_commands.describe(
    task_id="The ID of the task to edit",
    title="New task title (optional)",
    description="New task description (optional)",
    points="New point value (optional)",
    deadline_hours="New deadline in hours (optional)",
    deadline_datetime="New specific deadline YYYY-MM-DD HH:MM (optional)",
    reminder_hours="Reminder interval in hours (optional, 0 to disable)"
)
async def task_edit(
    interaction: discord.Interaction,
    task_id: int,
    title: str = None,
    description: str = None,
    points: int = None,
    deadline_hours: int = None,
    deadline_datetime: str = None,
    reminder_hours: int = None
):
    """Edit a task (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can edit tasks!",
            ephemeral=True
        )
        return
    
    # Calculate new deadline if provided
    new_deadline = None
    if deadline_datetime:
        try:
            new_deadline = datetime.datetime.strptime(deadline_datetime, "%Y-%m-%d %H:%M")
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid datetime format! Use: YYYY-MM-DD HH:MM (e.g., 2026-02-05 15:30)",
                ephemeral=True
            )
            return
    elif deadline_hours:
        new_deadline = datetime.datetime.now() + datetime.timedelta(hours=deadline_hours)
    
    success = await db.edit_task(
        task_id, 
        interaction.user.id, 
        title=title, 
        description=description, 
        point_value=points,
        deadline=new_deadline,
        reminder_interval_hours=reminder_hours
    )
    
    if success:
        embed = discord.Embed(
            title="✏️ Task Updated",
            description=f"Task #{task_id} has been updated.",
            color=discord.Color.blue()
        )
        
        if title:
            embed.add_field(name="New Title", value=title, inline=False)
        if description:
            embed.add_field(name="New Description", value=description, inline=False)
        if points:
            embed.add_field(name="New Points", value=str(points), inline=True)
        if new_deadline:
            embed.add_field(name="New Deadline", value=f"<t:{int(new_deadline.timestamp())}:R>", inline=True)
        if reminder_hours is not None:
            if reminder_hours == 0:
                embed.add_field(name="⏰ Reminders", value="Disabled", inline=True)
            else:
                embed.add_field(name="⏰ Reminders", value=f"Every {reminder_hours} hours", inline=True)
        
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Task not found or you don't have permission to edit it!",
            ephemeral=True
        )

# ============ REWARD COMMANDS ============

@bot.tree.command(name="reward_create", description="Create a new reward")
@app_commands.describe(
    title="Reward title",
    description="Reward description",
    cost="Point cost (default: 0)"
)
async def reward_create(
    interaction: discord.Interaction,
    title: str,
    description: str,
    cost: int = 0
):
    """Create a reward (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can create rewards!",
            ephemeral=True
        )
        return
    
    try:
        reward_id = await db.create_reward(interaction.user.id, title, description, cost)
    except Exception as e:
        if "UNIQUE constraint failed" in str(e):
            await interaction.response.send_message(
                f"❌ A reward named '{title}' already exists! Please use a different name.",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"❌ Failed to create reward: {str(e)}",
                ephemeral=True
            )
        return
    
    embed = discord.Embed(
        title="🎁 Reward Created",
        color=discord.Color.gold()
    )
    embed.add_field(name="Title", value=title, inline=False)
    embed.add_field(name="Description", value=description, inline=False)
    embed.add_field(name="Cost", value=f"{cost} points", inline=True)
    embed.set_footer(text=f"Reward ID: {reward_id}")
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="rewards", description="View available rewards")
async def rewards(interaction: discord.Interaction):
    """View rewards."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    # Get partner ID(s)
    if user['role'] == 'partner':
        partner_ids = [interaction.user.id]
    else:
        partners = await db.get_partners(interaction.user.id)
        if not partners:
            await interaction.response.send_message(
                "❌ You're not linked to a partner!",
                ephemeral=True
            )
            return
        partner_ids = [d['user_id'] for d in partners]
    
    # Collect rewards from all partners
    all_rewards = []
    for partner_id in partner_ids:
        rewards_list = await db.get_rewards(partner_id)
        all_rewards.extend(rewards_list)
    
    if not all_rewards:
        await interaction.response.send_message(
            "No rewards available yet!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="🎁 Available Rewards",
        color=discord.Color.gold()
    )
    
    for reward in all_rewards:
        value = f"{reward['description']}\n**Cost:** {reward['point_cost']} points"
        embed.add_field(
            name=f"{reward['id']}. {reward['title']}",
            value=value,
            inline=False
        )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="reward_assign", description="Assign a reward to a member")
@app_commands.describe(
    member="The member to reward",
    reward_id="The reward ID",
    reason="Reason for the reward (optional)"
)
async def reward_assign(
    interaction: discord.Interaction,
    member: discord.Member,
    reward_id: int,
    reason: str = None
):
    """Assign a reward and deduct points (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can assign rewards!",
            ephemeral=True
        )
        return
    
    # Get reward details
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute(
            "SELECT * FROM rewards WHERE id = ? AND partner_id = ?",
            (reward_id, interaction.user.id)
        ) as cursor:
            reward = await cursor.fetchone()
            if not reward:
                await interaction.response.send_message(
                    "❌ Reward not found!",
                    ephemeral=True
                )
                return
            reward = dict(reward)
    
    # Check if member can afford it
    member_user = await db.get_user(member.id)
    if not member_user:
        await interaction.response.send_message(
            "❌ Member not registered!",
            ephemeral=True
        )
        return
    
    if member_user['points'] < reward['point_cost']:
        await interaction.response.send_message(
            f"❌ {member.mention} doesn't have enough points! (Has: {member_user['points']}, Needs: {reward['point_cost']})",
            ephemeral=True
        )
        return
    
    # Deduct points
    new_total = await db.update_points(member.id, -reward['point_cost'])
    
    # Assign reward
    await db.assign_reward(member.id, interaction.user.id, reward_id, reason)
    
    embed = discord.Embed(
        title="🎁 Reward Assigned",
        description=f"Reward given to {member.mention}",
        color=discord.Color.gold()
    )
    embed.add_field(name="Reward", value=reward['title'], inline=False)
    embed.add_field(name="Cost", value=f"-{reward['point_cost']} points", inline=True)
    embed.add_field(name="New Balance", value=f"{new_total} points", inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify member
    try:
        notif = discord.Embed(
            title="🎉 Reward Received!",
            description=f"**{interaction.user.display_name}** has given you a reward!",
            color=discord.Color.gold()
        )
        notif.add_field(name="Reward", value=reward['title'], inline=False)
        notif.add_field(name="Description", value=reward['description'], inline=False)
        notif.add_field(name="Cost", value=f"-{reward['point_cost']} points", inline=True)
        notif.add_field(name="New Balance", value=f"{new_total} points", inline=True)
        if reason:
            notif.add_field(name="Reason", value=reason, inline=False)
        await member.send(embed=notif)
    except:
        pass

@bot.tree.command(name="reward_delete", description="Delete a reward")
@app_commands.describe(reward_name="The reward to delete")
@app_commands.autocomplete(reward_name=reward_autocomplete)
async def reward_delete(interaction: discord.Interaction, reward_name: str):
    """Delete a reward (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can delete rewards!",
            ephemeral=True
        )
        return
    
    # Look up reward by name
    reward = await db.get_reward_by_name(interaction.user.id, reward_name)
    if not reward:
        await interaction.response.send_message(
            f"❌ Reward '{reward_name}' not found!",
            ephemeral=True
        )
        return
    
    success = await db.delete_reward(reward['id'], interaction.user.id)
    if success:
        embed = discord.Embed(
            title="🗑️ Reward Deleted",
            description=f"**{reward_name}** has been permanently deleted.",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Failed to delete reward!",
            ephemeral=True
        )

@bot.tree.command(name="reward_edit", description="Edit an existing reward")
@app_commands.describe(
    reward_name="The reward to edit",
    new_title="New reward title (optional)",
    new_description="New reward description (optional)",
    new_cost="New point cost (optional)"
)
@app_commands.autocomplete(reward_name=reward_autocomplete)
async def reward_edit(
    interaction: discord.Interaction,
    reward_name: str,
    new_title: str = None,
    new_description: str = None,
    new_cost: int = None
):
    """Edit a reward (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can edit rewards!",
            ephemeral=True
        )
        return
    
    # Look up reward by name
    reward = await db.get_reward_by_name(interaction.user.id, reward_name)
    if not reward:
        await interaction.response.send_message(
            f"❌ Reward '{reward_name}' not found!",
            ephemeral=True
        )
        return
    
    success = await db.edit_reward(reward['id'], interaction.user.id, title=new_title, description=new_description, point_cost=new_cost)
    
    if success:
        embed = discord.Embed(
            title="✏️ Reward Updated",
            description=f"**{reward_name}** has been updated.",
            color=discord.Color.gold()
        )
        
        if new_title:
            embed.add_field(name="New Title", value=new_title, inline=False)
        if new_description:
            embed.add_field(name="New Description", value=new_description, inline=False)
        if new_cost is not None:
            embed.add_field(name="New Cost", value=f"{new_cost} points", inline=True)
        
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Failed to update reward!",
            ephemeral=True
        )

@bot.tree.command(name="reward_claim", description="Claim a reward with your points")
@app_commands.describe(
    reward_name="The reward to claim"
)
@app_commands.autocomplete(reward_name=reward_claim_autocomplete)
async def reward_claim(interaction: discord.Interaction, reward_name: str):
    """Claim a reward by spending points (member only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'member':
        await interaction.response.send_message(
            "❌ Only members can claim rewards!",
            ephemeral=True
        )
        return
    
    # Get partner(s)
    partners = await db.get_partners(interaction.user.id)
    if not partners:
        await interaction.response.send_message(
            "❌ You're not linked to a partner!",
            ephemeral=True
        )
        return
    
    # Get reward details from any of the partners by name
    reward = None
    reward_partner_id = None
    
    for partner in partners:
        result = await db.get_reward_by_name(partner['user_id'], reward_name)
        if result:
            reward = result
            reward_partner_id = partner['user_id']
            break
    
    if not reward:
        await interaction.response.send_message(
            f"❌ Reward '{reward_name}' not found! Use `/rewards` to see available rewards.",
            ephemeral=True
        )
        return
    
    # Check if member can afford it
    if user['points'] < reward['point_cost']:
        await interaction.response.send_message(
            f"❌ Not enough points! You have **{user['points']}** points, but need **{reward['point_cost']}** points.",
            ephemeral=True
        )
        return
    
    # Deduct points
    new_total = await db.update_points(interaction.user.id, -reward['point_cost'])
    
    # Assign reward
    await db.assign_reward(interaction.user.id, reward_partner_id, reward['id'], "Self-claimed")
    
    embed = discord.Embed(
        title="🎉 Reward Claimed!",
        description=f"You've successfully claimed a reward!",
        color=discord.Color.gold()
    )
    embed.add_field(name="Reward", value=reward['title'], inline=False)
    embed.add_field(name="Description", value=reward['description'], inline=False)
    embed.add_field(name="Cost", value=f"-{reward['point_cost']} points", inline=True)
    embed.add_field(name="New Balance", value=f"{new_total} points", inline=True)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify partner
    try:
        partner_user = await bot.fetch_user(reward_partner_id)
        notif = discord.Embed(
            title="🎁 Reward Claimed",
            description=f"**{interaction.user.display_name}** has claimed a reward!",
            color=discord.Color.gold()
        )
        notif.add_field(name="Reward", value=reward['title'], inline=False)
        notif.add_field(name="Cost", value=f"{reward['point_cost']} points", inline=True)
        notif.add_field(name="Member's New Balance", value=f"{new_total} points", inline=True)
        await partner_user.send(embed=notif)
    except:
        pass

# ============ CONSEQUENCE COMMANDS ============

@bot.tree.command(name="consequence_create", description="Create a new consequence")
@app_commands.describe(
    title="Consequence title",
    description="Consequence description"
)
async def consequence_create(
    interaction: discord.Interaction,
    title: str,
    description: str
):
    """Create a consequence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can create consequences!",
            ephemeral=True
        )
        return
    
    try:
        consequence_id = await db.create_consequence(interaction.user.id, title, description)
    except Exception as e:
        if "UNIQUE constraint failed" in str(e):
            await interaction.response.send_message(
                f"❌ A consequence named '{title}' already exists! Please use a different name.",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"❌ Failed to create consequence: {str(e)}",
                ephemeral=True
            )
        return
    
    embed = discord.Embed(
        title="⚠️ Consequence Created",
        color=discord.Color.red()
    )
    embed.add_field(name="Title", value=title, inline=False)
    embed.add_field(name="Description", value=description, inline=False)
    embed.set_footer(text=f"Consequence ID: {consequence_id}")
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="consequences", description="View available consequences")
async def consequences(interaction: discord.Interaction):
    """View consequences."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    # Get partner ID(s)
    if user['role'] == 'partner':
        partner_ids = [interaction.user.id]
    else:
        partners = await db.get_partners(interaction.user.id)
        if not partners:
            await interaction.response.send_message(
                "❌ You're not linked to a partner!",
                ephemeral=True
            )
            return
        partner_ids = [d['user_id'] for d in partners]
    
    # Collect consequences from all partners
    all_consequences = []
    for partner_id in partner_ids:
        consequences_list = await db.get_consequences(partner_id)
        all_consequences.extend(consequences_list)
    
    if not all_consequences:
        await interaction.response.send_message(
            "No consequences available yet!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="⚠️ Available Consequences",
        color=discord.Color.red()
    )
    
    for consequence in all_consequences:
        embed.add_field(
            name=f"{consequence['id']}. {consequence['title']}",
            value=consequence['description'],
            inline=False
        )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="consequence_delete", description="Delete a consequence")
@app_commands.describe(consequence_name="The consequence to delete")
@app_commands.autocomplete(consequence_name=consequence_autocomplete)
async def consequence_delete(interaction: discord.Interaction, consequence_name: str):
    """Delete a consequence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can delete consequences!",
            ephemeral=True
        )
        return
    
    # Look up consequence by name
    consequence = await db.get_consequence_by_name(interaction.user.id, consequence_name)
    if not consequence:
        await interaction.response.send_message(
            f"❌ Consequence '{consequence_name}' not found!",
            ephemeral=True
        )
        return
    
    success = await db.delete_consequence(consequence['id'], interaction.user.id)
    if success:
        embed = discord.Embed(
            title="🗑️ Consequence Deleted",
            description=f"**{consequence_name}** has been permanently deleted.",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Failed to delete consequence!",
            ephemeral=True
        )

@bot.tree.command(name="consequence_edit", description="Edit an existing consequence")
@app_commands.describe(
    consequence_name="The consequence to edit",
    new_title="New consequence title (optional)",
    new_description="New consequence description (optional)"
)
@app_commands.autocomplete(consequence_name=consequence_autocomplete)
async def consequence_edit(
    interaction: discord.Interaction,
    consequence_name: str,
    new_title: str = None,
    new_description: str = None
):
    """Edit a consequence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can edit consequences!",
            ephemeral=True
        )
        return
    
    # Look up consequence by name
    consequence = await db.get_consequence_by_name(interaction.user.id, consequence_name)
    if not consequence:
        await interaction.response.send_message(
            f"❌ Consequence '{consequence_name}' not found!",
            ephemeral=True
        )
        return
    
    success = await db.edit_consequence(consequence['id'], interaction.user.id, title=new_title, description=new_description)
    
    if success:
        embed = discord.Embed(
            title="✏️ Consequence Updated",
            description=f"**{consequence_name}** has been updated.",
            color=discord.Color.red()
        )
        
        if new_title:
            embed.add_field(name="New Title", value=new_title, inline=False)
        if new_description:
            embed.add_field(name="New Description", value=new_description, inline=False)
        
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Failed to update consequence!",
            ephemeral=True
        )

@bot.tree.command(name="consequence_assign", description="Assign a consequence to a member")
@app_commands.describe(
    member="The member to penalize",
    consequence_name="The consequence to assign",
    reason="Reason for the consequence (optional)",
    deadline_hours="Hours to complete (default: 24)",
    deadline_datetime="Specific deadline (YYYY-MM-DD HH:MM format, e.g., 2026-02-05 15:30)",
    point_penalty="Points deducted if not completed (default: 10)",
    forward_to="User who will receive the proof image (optional)",
    reminder_hours="Send reminders every X hours (optional, e.g., 12 for twice daily)"
)
@app_commands.autocomplete(consequence_name=consequence_autocomplete)
async def consequence_assign(
    interaction: discord.Interaction,
    member: discord.Member,
    consequence_name: str,
    reason: str = None,
    deadline_hours: int = 24,
    deadline_datetime: str = None,
    point_penalty: int = 10,
    forward_to: discord.Member = None,
    reminder_hours: int = None
):
    """Assign a consequence with proof requirement and deadline (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can assign consequences!",
            ephemeral=True
        )
        return
    
    # Look up consequence by name
    consequence = await db.get_consequence_by_name(interaction.user.id, consequence_name)
    if not consequence:
        await interaction.response.send_message(
            f"❌ Consequence '{consequence_name}' not found!",
            ephemeral=True
        )
        return
    
    consequence_id = consequence['id']
    
    # Calculate deadline - prioritize specific datetime over hours
    if deadline_datetime:
        try:
            deadline = datetime.datetime.strptime(deadline_datetime, "%Y-%m-%d %H:%M")
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid datetime format! Use: YYYY-MM-DD HH:MM (e.g., 2026-02-05 15:30)",
                ephemeral=True
            )
            return
    else:
        deadline = datetime.datetime.now() + datetime.timedelta(hours=deadline_hours)
    
    forward_to_id = forward_to.id if forward_to else None
    assignment_id = await db.assign_consequence(
        member.id, 
        interaction.user.id, 
        consequence_id, 
        reason, 
        deadline, 
        point_penalty,
        forward_to_id,
        reminder_hours
    )
    
    embed = discord.Embed(
        title="⚠️ Consequence Assigned",
        description=f"Consequence assigned to {member.mention}",
        color=discord.Color.red()
    )
    embed.add_field(name="Consequence", value=f"**{consequence_name}** (ID: {consequence_id})", inline=False)
    embed.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
    embed.add_field(name="Deadline", value=f"<t:{int(deadline.timestamp())}:R>", inline=False)
    embed.add_field(name="Point Penalty", value=f"{point_penalty} (doubles if late)", inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    if reminder_hours:
        embed.add_field(name="⏰ Reminders", value=f"Every {reminder_hours} hours", inline=True)
    if forward_to:
        embed.add_field(name="📸 Image Forward", value=f"Proof will be sent to {forward_to.mention}", inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Post to consequence channel if configured
    if config.CONSEQUENCE_CHANNEL_NAME and interaction.guild:
        await post_to_channel(interaction.guild, config.CONSEQUENCE_CHANNEL_NAME, embed)
    
    # Get consequence details for notification
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute(
            "SELECT title, description FROM consequences WHERE id = ?",
            (consequence_id,)
        ) as cursor:
            consequence_row = await cursor.fetchone()
            consequence_title = consequence_row[0] if consequence_row else "Unknown"
            consequence_desc = consequence_row[1] if consequence_row else ""
    
    # Notify member via DM
    try:
        notif = discord.Embed(
            title="⚠️ Consequence Assigned",
            description=f"**{interaction.user.display_name}** has assigned you a consequence.",
            color=discord.Color.red()
        )
        notif.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
        notif.add_field(name="Description", value=consequence_desc, inline=False)
        notif.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
        notif.add_field(name="Deadline", value=f"<t:{int(deadline.timestamp())}:R>", inline=True)
        notif.add_field(name="Point Penalty", value=f"-{point_penalty} points (doubles to -{point_penalty * 2} if late!)", inline=False)
        if reason:
            notif.add_field(name="Reason", value=reason, inline=False)
        if forward_to:
            notif.add_field(name="📸 Image Forward", value=f"⚠️ Your proof will be sent to {forward_to.display_name}", inline=False)
        notif.set_footer(text=f"Submit proof with: /consequence_complete {assignment_id} proof:<image>")
        await member.send(embed=notif)
        print(f"[DM] Sent consequence notification to {member.display_name}")
    except discord.Forbidden:
        print(f"[DM] User {member.display_name} has DMs disabled")
    except Exception as e:
        print(f"[DM] Failed to send DM to {member.display_name}: {e}")

@bot.tree.command(name="consequence_complete", description="Submit proof of consequence completion")
@app_commands.describe(
    assignment_id="The consequence assignment ID",
    proof="Image proof of consequence completion (required)"
)
async def consequence_complete(interaction: discord.Interaction, assignment_id: int, proof: discord.Attachment):
    """Submit proof of consequence completion."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'member':
        await interaction.response.send_message(
            "❌ Only members can complete consequences!",
            ephemeral=True
        )
        return
    
    # Require proof
    if not proof or not proof.content_type or not proof.content_type.startswith('image/'):
        await interaction.response.send_message(
            "❌ You must attach image proof!",
            ephemeral=True
        )
        return
    
    # Submit proof
    await db.submit_consequence_proof(assignment_id, proof.url)
    
    # Get consequence details
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT p.id, p.title, ap.forward_to_user_id
            FROM assigned_rewards_consequences ap
            JOIN consequences p ON ap.item_id = p.id
            WHERE ap.id = ? AND ap.type = 'consequence'
        """, (assignment_id,)) as cursor:
            row = await cursor.fetchone()
            consequence_id = row[0] if row else 0
            consequence_title = row[1] if row else "Unknown"
            forward_user_id = row[2] if row else None
    
    has_forward = forward_user_id is not None
    
    embed = discord.Embed(
        title="📤 Consequence Proof Submitted",
        description="Your consequence completion proof has been submitted for review.",
        color=discord.Color.orange()
    )
    embed.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
    embed.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
    if has_forward:
        embed.add_field(name="📸 Image Forward", value="⏳ Will be sent after approval", inline=True)
    embed.set_image(url=proof.url)
    embed.set_footer(text="You'll be notified when reviewed")
    
    await interaction.response.send_message(embed=embed)
    
    # Notify partner
    partner = await db.get_partner(interaction.user.id)
    if partner:
        try:
            partner_user = await bot.fetch_user(partner['user_id'])
            notif = discord.Embed(
                title="📥 Consequence Proof Submitted",
                description=f"**{interaction.user.display_name}** submitted consequence proof.",
                color=discord.Color.blue()
            )
            notif.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
            notif.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
            if has_forward:
                notif.add_field(name="📸 Forward Pending", value="Will be sent after approval", inline=True)
            notif.set_image(url=proof.url)
            notif.set_footer(text=f"Use /consequence_approve assignment:{assignment_id} or /consequence_reject assignment:{assignment_id}")
            await partner_user.send(embed=notif)
        except:
            pass

@bot.tree.command(name="consequence_approve", description="Approve a consequence completion")
@app_commands.describe(assignment="The consequence (select from dropdown or enter assignment ID)")
@app_commands.autocomplete(assignment=pending_consequence_assignment_autocomplete)
async def consequence_approve(interaction: discord.Interaction, assignment: str):
    """Approve consequence completion (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can approve consequences!",
            ephemeral=True
        )
        return
    
    # Convert assignment string to int (works for both autocomplete selection and manual ID entry)
    try:
        assignment_id = int(assignment)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid assignment ID! Please enter a number or select from the dropdown.",
            ephemeral=True
        )
        return
    
    refund_penalty = await db.approve_consequence_completion(assignment_id, interaction.user.id, True)
    if refund_penalty is None:
        await interaction.response.send_message(
            "❌ Consequence not found or already reviewed!",
            ephemeral=True
        )
        return
    
    # Get assignment details including forward user, proof URL, and consequence title
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT ap.member_id, ap.point_penalty, ap.forward_to_user_id, ap.proof_url, p.id, p.title
            FROM assigned_rewards_consequences ap
            JOIN consequences p ON ap.item_id = p.id
            WHERE ap.id = ? AND ap.type = 'consequence'
        """, (assignment_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                member_id = row[0]
                penalty = row[1]
                forward_user_id = row[2]
                proof_url = row[3]
                consequence_id = row[4]
                consequence_title = row[5]
                
                # Forward image to designated user if specified (ONLY on approval)
                forwarded = False
                if forward_user_id and proof_url:
                    try:
                        forward_user = await bot.fetch_user(forward_user_id)
                        member_user_obj = await bot.fetch_user(member_id)
                        forward_embed = discord.Embed(
                            title="📸 Consequence Proof Received",
                            description=f"**{member_user_obj.display_name}** completed a consequence and it was approved.",
                            color=discord.Color.purple()
                        )
                        forward_embed.add_field(name="Member", value=f"{member_user_obj.display_name}", inline=True)
                        forward_embed.set_image(url=proof_url)
                        forward_embed.set_footer(text=f"Assignment ID: {assignment_id}")
                        await forward_user.send(embed=forward_embed)
                        forwarded = True
                    except:
                        pass
                
                # If it was late, refund the penalty
                if refund_penalty > 0:
                    new_total = await db.update_points(member_id, refund_penalty)
                    desc = f"Consequence #{assignment_id} approved.\n✨ **Late penalty refunded!**"
                else:
                    new_total = await db.get_user(member_id)
                    new_total = new_total['points'] if new_total else 0
                    desc = f"Consequence #{assignment_id} approved."
                
                if forwarded:
                    desc += "\n📸 **Image forwarded to designated user**"
                
                embed = discord.Embed(
                    title="✅ Consequence Approved",
                    description=desc,
                    color=discord.Color.green()
                )
                embed.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
                if refund_penalty > 0:
                    embed.add_field(name="Refunded", value=f"+{refund_penalty} points", inline=True)
                if forwarded:
                    embed.add_field(name="Forwarded", value="✅ Image sent", inline=True)
                
                await interaction.response.send_message(embed=embed)
                
                # Notify member
                try:
                    member_user = await bot.fetch_user(member_id)
                    notif_desc = f"Your consequence completion was approved!"
                    if refund_penalty > 0:
                        notif_desc += f"\n🎉 **Penalty refunded: +{refund_penalty} points!**"
                    if forwarded:
                        notif_desc += f"\n📸 **Your proof was forwarded**"
                    
                    notif = discord.Embed(
                        title="✅ Consequence Approved",
                        description=notif_desc,
                        color=discord.Color.green()
                    )
                    notif.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
                    notif.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
                    notif.add_field(name="Total Points", value=str(new_total), inline=True)
                    await member_user.send(embed=notif)
                except:
                    pass

@bot.tree.command(name="consequence_reject", description="Reject a consequence completion")
@app_commands.describe(
    assignment="The consequence (select from dropdown or enter assignment ID)",
    reason="Reason for rejection"
)
@app_commands.autocomplete(assignment=pending_consequence_assignment_autocomplete)
async def consequence_reject(interaction: discord.Interaction, assignment: str, reason: str = None):
    """Reject consequence completion (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can reject consequences!",
            ephemeral=True
        )
        return
    
    # Convert assignment string to int (works for both autocomplete selection and manual ID entry)
    try:
        assignment_id = int(assignment)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid assignment ID! Please enter a number or select from the dropdown.",
            ephemeral=True
        )
        return
    
    result = await db.approve_consequence_completion(assignment_id, interaction.user.id, False)
    if result is None:
        await interaction.response.send_message(
            "❌ Consequence not found or already reviewed!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="❌ Consequence Rejected",
        description=f"Consequence #{assignment_id} rejected.",
        color=discord.Color.red()
    )
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify member
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT ap.member_id, p.id, p.title
            FROM assigned_rewards_consequences ap
            JOIN consequences p ON ap.item_id = p.id
            WHERE ap.id = ? AND ap.type = 'consequence'
        """, (assignment_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                member_id = row[0]
                consequence_id = row[1]
                consequence_title = row[2]
                
                try:
                    member_user = await bot.fetch_user(member_id)
                    notif = discord.Embed(
                        title="❌ Consequence Rejected",
                        description="Your consequence proof was rejected. You must resubmit.",
                        color=discord.Color.red()
                    )
                    notif.add_field(name="Consequence", value=f"**{consequence_title}** (ID: {consequence_id})", inline=False)
                    notif.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
                    if reason:
                        notif.add_field(name="Reason", value=reason, inline=False)
                    notif.set_footer(text=f"Resubmit with: /consequence_complete {assignment_id} proof:<image>")
                    await member_user.send(embed=notif)
                except:
                    pass

@bot.tree.command(name="consequence_cancel", description="Cancel a consequence and refund points if deducted")
@app_commands.describe(
    assignment_id="The consequence assignment ID",
    reason="Reason for cancellation"
)
async def consequence_cancel(interaction: discord.Interaction, assignment_id: int, reason: str = None):
    """Cancel consequence and refund points if already deducted (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can cancel consequences!",
            ephemeral=True
        )
        return
    
    result = await db.cancel_consequence(assignment_id, interaction.user.id)
    if result is None:
        await interaction.response.send_message(
            "❌ Consequence not found or already reviewed!",
            ephemeral=True
        )
        return
    
    # Refund points if they were deducted
    refund_text = ""
    if result['refund_penalty'] > 0:
        new_total = await db.update_points(result['member_id'], result['refund_penalty'])
        refund_text = f"\n💰 **+{result['refund_penalty']} points refunded!**"
    
    embed = discord.Embed(
        title="❌ Consequence Cancelled",
        description=f"Consequence #{assignment_id} has been cancelled.{refund_text}",
        color=discord.Color.orange()
    )
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify member
    try:
        member_user = await bot.fetch_user(result['member_id'])
        notif_desc = "Your consequence has been cancelled by your partner.\n✅ **No resubmission needed.**"
        if result['refund_penalty'] > 0:
            notif_desc += f"\n💚 **+{result['refund_penalty']} points refunded!**"
        
        notif = discord.Embed(
            title="❌ Consequence Cancelled",
            description=notif_desc,
            color=discord.Color.green() if result['refund_penalty'] > 0 else discord.Color.orange()
        )
        if reason:
            notif.add_field(name="Reason", value=reason, inline=False)
        await member_user.send(embed=notif)
    except:
        pass

@bot.tree.command(name="consequence_remind", description="Send a reminder to member about active consequence")
@app_commands.describe(
    assignment_id="The consequence assignment ID to remind about"
)
async def consequence_remind(interaction: discord.Interaction, assignment_id: int):
    """Send a reminder DM to member about their consequence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can send reminders!",
            ephemeral=True
        )
        return
    
    # Get consequence assignment details
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT ap.*, p.title, p.description
            FROM assigned_rewards_consequences ap
            JOIN consequences p ON ap.item_id = p.id
            WHERE ap.id = ? AND ap.type = 'consequence' AND ap.partner_id = ? AND ap.completion_status = 'pending'
        """, (assignment_id, interaction.user.id)) as cursor:
            row = await cursor.fetchone()
            if not row:
                await interaction.response.send_message(
                    "❌ Consequence assignment not found, already completed, or you don't own it!",
                    ephemeral=True
                )
                return
            
            assignment = dict(row)
    
    # Send reminder to member
    try:
        member_user = await bot.fetch_user(assignment['member_id'])
        
        deadline_ts = int(datetime.datetime.fromisoformat(assignment['deadline']).timestamp()) if assignment['deadline'] else 0
        
        reminder = discord.Embed(
            title="⏰ Consequence Reminder",
            description=f"🔔 **Reminder from {interaction.user.display_name}**\n\nYou have a pending consequence:\n\n**{assignment['title']}**\n{assignment['description']}",
            color=discord.Color.orange()
        )
        reminder.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
        if deadline_ts > 0:
            reminder.add_field(name="Deadline", value=f"<t:{deadline_ts}:R>", inline=True)
        reminder.add_field(name="Point Penalty", value=f"-{assignment['point_penalty']} points (doubles if late!)", inline=True)
        if assignment['reason']:
            reminder.add_field(name="Reason", value=assignment['reason'], inline=False)
        reminder.set_footer(text=f"Submit proof with: /consequence_complete {assignment_id} proof:<image>")
        
        await member_user.send(embed=reminder)
        
        # Confirm to partner
        await interaction.response.send_message(
            f"✅ Reminder sent to <@{assignment['member_id']}>!",
            ephemeral=True
        )
    except discord.Forbidden:
        await interaction.response.send_message(
            "❌ Could not send reminder - user has DMs disabled.",
            ephemeral=True
        )
    except Exception as e:
        await interaction.response.send_message(
            f"❌ Failed to send reminder: {str(e)}",
            ephemeral=True
        )

@bot.tree.command(name="consequence_pending", description="View pending consequence submissions awaiting review")
async def consequence_pending(interaction: discord.Interaction):
    """View pending consequence submissions (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can view pending consequences!",
            ephemeral=True
        )
        return
    
    pending_list = await db.get_pending_consequences(interaction.user.id)
    
    if not pending_list:
        await interaction.response.send_message(
            "✅ No pending consequence submissions!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="📋 Pending Consequence Submissions",
        description=f"{len(pending_list)} consequence(s) awaiting review",
        color=discord.Color.orange()
    )
    
    for item in pending_list[:10]:  # Show max 10
        value = f"**Member:** {item['member_name']}\n**Consequence:** {item['title']}\n**Status:** {item['completion_status'].capitalize()}"
        if item.get('submitted_at'):
            value += f"\n**Submitted:** <t:{int(datetime.datetime.fromisoformat(item['submitted_at']).timestamp())}:R>"
        if item.get('proof_url'):
            value += f"\n[View Proof]({item['proof_url']})"
        embed.add_field(
            name=f"Assignment ID: {item['id']}",
            value=value,
            inline=False
        )
    
    embed.set_footer(text="Use /consequence_approve or /consequence_reject to review")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="consequences_active", description="View your active consequences")
async def consequences_active(interaction: discord.Interaction):
    """View active consequences (member only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'member':
        await interaction.response.send_message(
            "❌ Only members can view active consequences!",
            ephemeral=True
        )
        return
    
    active_list = await db.get_active_consequences(interaction.user.id)
    
    if not active_list:
        await interaction.response.send_message(
            "✅ No active consequences!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="⚠️ Your Active Consequences",
        description=f"{len(active_list)} consequence(s) pending",
        color=discord.Color.red()
    )
    
    for item in active_list[:10]:
        deadline_ts = int(datetime.datetime.fromisoformat(item['deadline']).timestamp()) if item['deadline'] else 0
        value = f"**{item['title']}**\n{item['description']}\n**Penalty:** -{item['point_penalty']} points (doubles if late!)\n**Deadline:** <t:{deadline_ts}:R>"
        embed.add_field(
            name=f"Assignment ID: {item['id']}",
            value=value,
            inline=False
        )
    
    embed.set_footer(text="Submit proof with /consequence_complete <id> proof:<image>")
    await interaction.response.send_message(embed=embed)

# ============ AUTO-CONSEQUENCE COMMANDS ============

@bot.tree.command(name="task_link_consequence", description="Link a consequence to auto-assign when task deadline is missed")
@app_commands.describe(
    task_id="The task ID to link",
    consequence_id="The consequence ID to auto-assign on failure"
)
async def task_link_consequence(interaction: discord.Interaction, task_id: int, consequence_id: int):
    """Link consequence to task (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can link consequences!",
            ephemeral=True
        )
        return
    
    success = await db.link_task_consequence(task_id, consequence_id, interaction.user.id)
    if success:
        embed = discord.Embed(
            title="🔗 Consequence Linked to Task",
            description=f"Consequence #{consequence_id} will be auto-assigned if Task #{task_id} deadline is missed.",
            color=discord.Color.blue()
        )
        await interaction.response.send_message(embed=embed)
    else:
        await interaction.response.send_message(
            "❌ Task or consequence not found, or you don't own them!",
            ephemeral=True
        )

@bot.tree.command(name="threshold_create", description="Auto-assign consequence when points drop below threshold")
@app_commands.describe(
    threshold_points="Point threshold (consequence assigned when below this)",
    consequence_id="The consequence ID to auto-assign",
    member="Specific member (leave blank for all your members)"
)
async def threshold_create(
    interaction: discord.Interaction,
    threshold_points: int,
    consequence_id: int,
    member: discord.Member = None
):
    """Create point threshold trigger (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can create thresholds!",
            ephemeral=True
        )
        return
    
    member_id = member.id if member else None
    threshold_id = await db.create_point_threshold(
        interaction.user.id,
        threshold_points,
        consequence_id,
        member_id
    )
    
    target = member.mention if member else "all your members"
    embed = discord.Embed(
        title="🎯 Point Threshold Created",
        description=f"Consequence #{consequence_id} will be auto-assigned to {target} when points drop below {threshold_points}.",
        color=discord.Color.orange()
    )
    embed.set_footer(text=f"Threshold ID: {threshold_id} | Triggers max once per 24 hours")
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="thresholds", description="View your point thresholds")
async def thresholds(interaction: discord.Interaction):
    """View point thresholds (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can view thresholds!",
            ephemeral=True
        )
        return
    
    thresholds_list = await db.get_point_thresholds(interaction.user.id)
    
    if not thresholds_list:
        await interaction.response.send_message(
            "No thresholds set up yet!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="🎯 Your Point Thresholds",
        color=discord.Color.orange()
    )
    
    for t in thresholds_list:
        target = t.get('member_name', 'All members')
        value = f"**Target:** {target}\n**Consequence:** {t['consequence_title']}\n**Threshold:** < {t['threshold_points']} points"
        embed.add_field(
            name=f"ID: {t['id']}",
            value=value,
            inline=False
        )
    
    embed.set_footer(text="Delete with: /threshold_delete <id>")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="threshold_delete", description="Delete a point threshold")
@app_commands.describe(threshold_id="The threshold ID to delete")
async def threshold_delete(interaction: discord.Interaction, threshold_id: int):
    """Delete point threshold (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can delete thresholds!",
            ephemeral=True
        )
        return
    
    success = await db.delete_point_threshold(threshold_id, interaction.user.id)
    if success:
        await interaction.response.send_message("✅ Threshold deleted!", ephemeral=True)
    else:
        await interaction.response.send_message(
            "❌ Threshold not found or you don't own it!",
            ephemeral=True
        )

@bot.tree.command(name="consequence_assign_random", description="Assign a random consequence to a member")
@app_commands.describe(
    member="The member to penalize",
    reason="Reason for consequence (optional)",
    deadline_hours="Hours to complete (default: 24)",
    deadline_datetime="Specific deadline (YYYY-MM-DD HH:MM format, e.g., 2026-02-05 15:30)",
    point_penalty="Points deducted if not completed (default: 10)",
    forward_to="User who will receive the proof image (optional)"
)
async def consequence_assign_random(
    interaction: discord.Interaction,
    member: discord.Member,
    reason: str = None,
    deadline_hours: int = 24,
    deadline_datetime: str = None,
    point_penalty: int = 10,
    forward_to: discord.Member = None
):
    """Assign random consequence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can assign consequences!",
            ephemeral=True
        )
        return
    
    # Get random consequence
    consequence = await db.get_random_consequence(interaction.user.id)
    if not consequence:
        await interaction.response.send_message(
            "❌ No consequences available! Create some first with /consequence_create",
            ephemeral=True
        )
        return
    
    # Calculate deadline - prioritize specific datetime over hours
    if deadline_datetime:
        try:
            deadline = datetime.datetime.strptime(deadline_datetime, "%Y-%m-%d %H:%M")
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid datetime format! Use: YYYY-MM-DD HH:MM (e.g., 2026-02-05 15:30)",
                ephemeral=True
            )
            return
    else:
        deadline = datetime.datetime.now() + datetime.timedelta(hours=deadline_hours)
    
    forward_to_id = forward_to.id if forward_to else None
    assignment_id = await db.assign_consequence(
        member.id,
        interaction.user.id,
        consequence['id'],
        reason or "Random consequence",
        deadline,
        point_penalty,
        forward_to_id
    )
    
    embed = discord.Embed(
        title="🎲 Random Consequence Assigned",
        description=f"**{consequence['title']}** assigned to {member.mention}",
        color=discord.Color.purple()
    )
    embed.add_field(name="Description", value=consequence['description'], inline=False)
    embed.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
    embed.add_field(name="Deadline", value=f"<t:{int(deadline.timestamp())}:R>", inline=True)
    embed.add_field(name="Point Penalty", value=f"{point_penalty} (doubles if late)", inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    if forward_to:
        embed.add_field(name="📸 Image Forward", value=f"Proof will be sent to {forward_to.mention}", inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify member
    try:
        notif = discord.Embed(
            title="🎲 Random Consequence Assigned",
            description=f"**{interaction.user.display_name}** rolled the dice and assigned you a consequence!",
            color=discord.Color.purple()
        )
        notif.add_field(name="Consequence", value=consequence['title'], inline=False)
        notif.add_field(name="Description", value=consequence['description'], inline=False)
        notif.add_field(name="Assignment ID", value=str(assignment_id), inline=True)
        notif.add_field(name="Deadline", value=f"<t:{int(deadline.timestamp())}:R>", inline=True)
        notif.add_field(name="Point Penalty", value=f"-{point_penalty} points (doubles to -{point_penalty * 2} if late!)", inline=False)
        if reason:
            notif.add_field(name="Reason", value=reason, inline=False)
        if forward_to:
            notif.add_field(name="📸 Image Forward", value=f"⚠️ Your proof will be sent to {forward_to.display_name}", inline=False)
        notif.set_footer(text=f"Submit proof with: /consequence_complete {assignment_id} proof:<image>")
        await member.send(embed=notif)
    except:
        pass

# ============ APPROVAL COMMANDS ============

@bot.tree.command(name="approve", description="Approve a pending task completion")
@app_commands.describe(completion="The task completion to approve")
@app_commands.autocomplete(completion=pending_task_completion_autocomplete)
async def approve(interaction: discord.Interaction, completion: str):
    """Approve a task completion (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can approve task completions!",
            ephemeral=True
        )
        return
    
    # Convert completion string to int (autocomplete returns string ID)
    try:
        completion_id = int(completion)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid completion ID!",
            ephemeral=True
        )
        return
    
    points = await db.approve_task_completion(completion_id, interaction.user.id, True)
    if points is None:
        await interaction.response.send_message(
            "❌ Completion not found or already reviewed!",
            ephemeral=True
        )
        return
    
    # Get completion details to notify member and check if task was late
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT tc.member_id, tc.task_id, t.deadline, t.active, t.title
            FROM task_completions tc
            JOIN tasks t ON tc.task_id = t.id
            WHERE tc.id = ?
        """, (completion_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                member_id = row[0]
                task_id = row[1]
                deadline = row[2]
                was_late = row[3] == 0  # Task was deactivated due to missed deadline
                task_title = row[4]
                
                # Award points (double if it was late to refund the deduction)
                points_to_award = points * 2 if was_late else points
                
                # Get current user data to calculate old points
                user_data = await db.get_user(member_id)
                old_points = user_data['points'] if user_data else 0
                
                # Update points
                new_total = await db.update_points(member_id, points_to_award)
                
                description = f"Task completion #{completion_id} has been approved."
                if was_late:
                    description += "\n⚠️ **Late submission - Points refunded!**"
                
                embed = discord.Embed(
                    title="✅ Task Approved!",
                    description=description,
                    color=discord.Color.green()
                )
                embed.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                embed.add_field(name="Points Awarded", value=str(points_to_award), inline=True)
                embed.add_field(name="Completion ID", value=str(completion_id), inline=True)
                if was_late:
                    embed.add_field(name="Note", value=f"Refunded {points} deducted points + {points} task points", inline=False)
                
                await interaction.response.send_message(embed=embed)
                
                # Post to approval channel if configured
                if config.APPROVAL_CHANNEL_NAME and interaction.guild:
                    await post_to_channel(interaction.guild, config.APPROVAL_CHANNEL_NAME, embed)
                
                # Check for newly affordable rewards
                affordable_rewards = await db.get_affordable_rewards(member_id, new_total)
                newly_affordable = [r for r in affordable_rewards if r['point_cost'] > old_points]
                
                # Notify member
                try:
                    member_user = await bot.fetch_user(member_id)
                    notif_desc = f"Your task completion has been approved by {interaction.user.display_name}!"
                    if was_late:
                        notif_desc += "\n🎉 **Late penalty refunded!**"
                    
                    notif = discord.Embed(
                        title="🎉 Task Approved!",
                        description=notif_desc,
                        color=discord.Color.green()
                    )
                    notif.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                    notif.add_field(name="Points Earned", value=str(points_to_award), inline=True)
                    notif.add_field(name="Total Points", value=str(new_total), inline=True)
                    
                    # Add newly affordable rewards notification (show the most expensive newly unlocked)
                    if newly_affordable:
                        # Sort by cost descending and show the highest newly unlocked reward
                        most_valuable = sorted(newly_affordable, key=lambda r: r['point_cost'], reverse=True)[0]
                        notif.add_field(
                            name="🎉 New Reward Unlocked!",
                            value=f"✨ **{most_valuable['title']}**\n{most_valuable['description']}\n💰 **Cost:** {most_valuable['point_cost']} points",
                            inline=False
                        )
                        notif.set_footer(text="You've reached a new reward threshold!")
                    
                    await member_user.send(embed=notif)
                except:
                    pass

@bot.tree.command(name="reject", description="Reject a pending task completion (deadline stays the same)")
@app_commands.describe(
    completion="The task completion to reject",
    reason="Reason for rejection (optional)"
)
@app_commands.autocomplete(completion=pending_task_completion_autocomplete)
async def reject(interaction: discord.Interaction, completion: str, reason: str = None):
    """Reject a task completion - deadline remains the same (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can reject task completions!",
            ephemeral=True
        )
        return
    
    # Convert completion string to int
    try:
        completion_id = int(completion)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid completion ID!",
            ephemeral=True
        )
        return
    
    points = await db.approve_task_completion(completion_id, interaction.user.id, False)
    if points is None:
        await interaction.response.send_message(
            "❌ Completion not found or already reviewed!",
            ephemeral=True
        )
        return
    
    # Get completion details to notify member
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT tc.member_id, tc.task_id, t.title
            FROM task_completions tc
            JOIN tasks t ON tc.task_id = t.id
            WHERE tc.id = ?
        """, (completion_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                member_id = row[0]
                task_id = row[1]
                task_title = row[2]
                
                embed = discord.Embed(
                    title="❌ Task Rejected",
                    description=f"Task completion #{completion_id} has been rejected.\n⏰ **Deadline remains the same.**",
                    color=discord.Color.red()
                )
                embed.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                embed.add_field(name="Completion ID", value=str(completion_id), inline=True)
                if reason:
                    embed.add_field(name="Reason", value=reason, inline=False)
                
                await interaction.response.send_message(embed=embed)
                
                # Post to approval channel if configured
                if config.APPROVAL_CHANNEL_NAME and interaction.guild:
                    await post_to_channel(interaction.guild, config.APPROVAL_CHANNEL_NAME, embed)
                
                # Notify member
                try:
                    member_user = await bot.fetch_user(member_id)
                    notif = discord.Embed(
                        title="❌ Task Rejected",
                        description=f"Your task completion was rejected by {interaction.user.display_name}.",
                        color=discord.Color.red()
                    )
                    notif.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                    notif.add_field(name="Completion ID", value=str(completion_id), inline=True)
                    if reason:
                        notif.add_field(name="Reason", value=reason, inline=False)
                    notif.set_footer(text="⏰ Deadline remains the same. Submit again!")
                    await member_user.send(embed=notif)
                except:
                    pass

@bot.tree.command(name="reject_cancel", description="Reject task and reset deadline to next occurrence")
@app_commands.describe(
    completion="The task completion to reject",
    reason="Reason for cancellation (optional)"
)
@app_commands.autocomplete(completion=pending_task_completion_autocomplete)
async def reject_cancel(interaction: discord.Interaction, completion: str, reason: str = None):
    """Reject task completion and reset deadline to next occurrence (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can reject task completions!",
            ephemeral=True
        )
        return
    
    # Convert completion string to int
    try:
        completion_id = int(completion)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid completion ID!",
            ephemeral=True
        )
        return
    
    # Reject and reset deadline
    points = await db.approve_task_completion(completion_id, interaction.user.id, False, reset_deadline_on_reject=True)
    if points is None:
        await interaction.response.send_message(
            "❌ Completion not found or already reviewed!",
            ephemeral=True
        )
        return
    
    # Get completion details to notify member
    import aiosqlite
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        async with database.execute("""
            SELECT tc.member_id, tc.task_id, t.title
            FROM task_completions tc
            JOIN tasks t ON tc.task_id = t.id
            WHERE tc.id = ?
        """, (completion_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                member_id = row[0]
                task_id = row[1]
                task_title = row[2]
                
                embed = discord.Embed(
                    title="❌ Task Rejected & Reset",
                    description=f"Task completion #{completion_id} rejected.\n🔄 **Deadline reset to next occurrence.**",
                    color=discord.Color.orange()
                )
                embed.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                embed.add_field(name="Completion ID", value=str(completion_id), inline=True)
                if reason:
                    embed.add_field(name="Reason", value=reason, inline=False)
                
                await interaction.response.send_message(embed=embed)
                
                # Post to approval channel if configured
                if config.APPROVAL_CHANNEL_NAME and interaction.guild:
                    await post_to_channel(interaction.guild, config.APPROVAL_CHANNEL_NAME, embed)
                
                # Notify member
                try:
                    member_user = await bot.fetch_user(member_id)
                    notif = discord.Embed(
                        title="❌ Task Rejected & Reset",
                        description=f"Your task was rejected by {interaction.user.display_name}.",
                        color=discord.Color.orange()
                    )
                    notif.add_field(name="Task", value=f"**{task_title}** (ID: {task_id})", inline=False)
                    notif.add_field(name="Completion ID", value=str(completion_id), inline=True)
                    if reason:
                        notif.add_field(name="Reason", value=reason, inline=False)
                    notif.set_footer(text="🔄 Deadline has been reset to next occurrence.")
                    await member_user.send(embed=notif)
                except:
                    pass

@bot.tree.command(name="verify", description="Manually verify a task without proof (partner override)")
@app_commands.describe(
    member="The member who completed the task",
    task_id="The task ID to verify"
)
async def verify(interaction: discord.Interaction, member: discord.Member, task_id: int):
    """Manually verify task completion without proof (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can verify tasks!",
            ephemeral=True
        )
        return
    
    # Submit and immediately approve
    completion_id = await db.submit_task_completion(task_id, member.id, None)
    if completion_id is None:
        await interaction.response.send_message(
            "❌ Task not found!",
            ephemeral=True
        )
        return
    
    points = await db.approve_task_completion(completion_id, interaction.user.id, True)
    if points:
        new_total = await db.update_points(member.id, points)
        
        embed = discord.Embed(
            title="✅ Task Verified",
            description=f"Task manually verified for {member.mention}",
            color=discord.Color.green()
        )
        embed.add_field(name="Points Awarded", value=str(points), inline=True)
        embed.add_field(name="New Total", value=str(new_total), inline=True)
        
        await interaction.response.send_message(embed=embed)
        
        # Notify member
        try:
            notif = discord.Embed(
                title="✅ Task Verified",
                description=f"**{interaction.user.display_name}** verified your task completion!",
                color=discord.Color.green()
            )
            notif.add_field(name="Points Earned", value=str(points), inline=True)
            notif.add_field(name="Total Points", value=str(new_total), inline=True)
            await member.send(embed=notif)
        except:
            pass

@bot.tree.command(name="pending", description="View pending task completions")
async def pending(interaction: discord.Interaction):
    """View pending task completions (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can view pending completions!",
            ephemeral=True
        )
        return
    
    pending_list = await db.get_pending_completions(interaction.user.id)
    
    if not pending_list:
        await interaction.response.send_message(
            "✅ No pending task completions!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="📋 Pending Task Completions",
        description=f"{len(pending_list)} task(s) awaiting review",
        color=discord.Color.orange()
    )
    
    for item in pending_list[:10]:  # Show max 10
        value = f"**Member:** {item['member_name']}\n**Task:** {item['title']}\n**Submitted:** <t:{int(datetime.datetime.fromisoformat(item['submitted_at']).timestamp())}:R>"
        if item['proof_url']:
            value += f"\n[View Proof]({item['proof_url']})"
        embed.add_field(
            name=f"Completion ID: {item['id']}",
            value=value,
            inline=False
        )
    
    embed.set_footer(text="Use /approve <id> or /reject <id> to review")
    await interaction.response.send_message(embed=embed)

# ============ POINTS AND STATS COMMANDS ============

@bot.tree.command(name="points", description="Check your points or a member's points")
@app_commands.describe(member="Check points for this member (partners only)")
async def points(interaction: discord.Interaction, member: discord.Member = None):
    """Check points."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    # Determine whose points to show
    if member:
        if user['role'] != 'partner':
            await interaction.response.send_message(
                "❌ Only partners can view others' points!",
                ephemeral=True
            )
            return
        target = await db.get_user(member.id)
        target_name = member.display_name
    else:
        target = user
        target_name = "You"
    
    if not target:
        await interaction.response.send_message(
            "❌ User not registered!",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="💸 Points Balance",
        description=f"{target_name} {'have' if target_name == 'You' else 'has'} **{target['points']}** points",
        color=discord.Color.purple()
    )
    
    # If member checking their own points, show affordable rewards
    if target_name == "You" and user['role'] == 'member':
        affordable_rewards = await db.get_affordable_rewards(interaction.user.id, target['points'])
        if affordable_rewards:
            rewards_text = "\n".join([f"✨ **{r['title']}** - {r['point_cost']} points" for r in affordable_rewards[:5]])
            embed.add_field(name="🎁 Rewards You Can Afford", value=rewards_text, inline=False)
        else:
            embed.add_field(name="🎁 Rewards", value="Keep earning points to unlock rewards!", inline=False)
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="points_give", description="Give or take points from a member")
@app_commands.describe(
    member="The member to give/take points from",
    amount="Amount of points (positive to give, negative to take)",
    reason="Reason for the point adjustment (optional)"
)
async def points_give(interaction: discord.Interaction, member: discord.Member, amount: int, reason: str = None):
    """Manually give or take points (partner only)."""
    user = await db.get_user(interaction.user.id)
    if not user or user['role'] != 'partner':
        await interaction.response.send_message(
            "❌ Only partners can give/take points!",
            ephemeral=True
        )
        return
    
    # Verify relationship
    members = await db.get_members(interaction.user.id)
    if not any(s['user_id'] == member.id for s in members):
        await interaction.response.send_message(
            f"❌ {member.mention} is not linked to you!",
            ephemeral=True
        )
        return
    
    # Update points
    new_total = await db.update_points(member.id, amount)
    
    # Create embed
    action = "given to" if amount > 0 else "taken from"
    embed = discord.Embed(
        title="💰 Points Adjusted",
        description=f"{abs(amount)} points {action} {member.mention}",
        color=discord.Color.green() if amount > 0 else discord.Color.red()
    )
    embed.add_field(name="New Total", value=str(new_total), inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    
    await interaction.response.send_message(embed=embed)
    
    # Notify member
    try:
        notif_desc = f"**{interaction.user.display_name}** {'gave you' if amount > 0 else 'took'} **{abs(amount)}** points"
        if reason:
            notif_desc += f"\n\n**Reason:** {reason}"
        
        notif = discord.Embed(
            title="💰 Points Adjusted" if amount > 0 else "⚠️ Points Deducted",
            description=notif_desc,
            color=discord.Color.green() if amount > 0 else discord.Color.orange()
        )
        notif.add_field(name="New Total", value=str(new_total), inline=True)
        await member.send(embed=notif)
    except:
        pass

@bot.tree.command(name="stats", description="View task completion statistics")
@app_commands.describe(
    member="View stats for this member (partners only)",
    days="Number of days to show (default: 7)"
)
async def stats(interaction: discord.Interaction, member: discord.Member = None, days: int = 7):
    """View statistics."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    # Determine whose stats to show
    if member:
        if user['role'] != 'partner':
            await interaction.response.send_message(
                "❌ Only partners can view others' stats!",
                ephemeral=True
            )
            return
        target_id = member.id
        target_name = member.display_name
    else:
        if user['role'] == 'partner':
            await interaction.response.send_message(
                "❌ Specify a member to view their stats!",
                ephemeral=True
            )
            return
        target_id = interaction.user.id
        target_name = "Your"
    
    stats_data = await db.get_task_stats(target_id, days)
    
    embed = discord.Embed(
        title=f"📊 {target_name} Stats (Last {days} Days)",
        color=discord.Color.blue()
    )
    embed.add_field(name="Total Completions", value=str(stats_data['total_completions']), inline=True)
    embed.add_field(name="Total Points Earned", value=str(stats_data['total_points']), inline=True)
    
    # Create graph if there's data
    if stats_data['daily_stats']:
        dates = [s['date'] for s in stats_data['daily_stats']]
        counts = [s['count'] for s in stats_data['daily_stats']]
        
        plt.figure(figsize=(10, 5))
        plt.bar(dates, counts, color='#5865F2')
        plt.xlabel('Date')
        plt.ylabel('Tasks Completed')
        plt.title(f'{target_name} Task Completion')
        plt.xticks(rotation=45)
        plt.tight_layout()
        
        # Save to buffer
        buf = io.BytesIO()
        plt.savefig(buf, format='png')
        buf.seek(0)
        plt.close()
        
        file = discord.File(buf, filename='stats.png')
        embed.set_image(url='attachment://stats.png')
        await interaction.response.send_message(embed=embed, file=file)
    else:
        await interaction.response.send_message(embed=embed)

# ============ UTILITY COMMANDS ============

@bot.tree.command(name="timezone", description="Set your timezone for deadline calculations")
@app_commands.describe(
    timezone="Timezone (e.g., EST, CST, PST, GMT, UTC)"
)
async def timezone(interaction: discord.Interaction, timezone: str = None):
    """Set or view user's timezone."""
    user = await db.get_user(interaction.user.id)
    if not user:
        await interaction.response.send_message(
            "❌ You need to register first! Use `/register`",
            ephemeral=True
        )
        return
    
    if timezone is None:
        # Show current timezone
        current_tz = await db.get_user_timezone(interaction.user.id)
        tz = pytz.timezone(current_tz)
        now = datetime.datetime.now(tz)
        
        embed = discord.Embed(
            title="⏰ Your Timezone Settings",
            color=discord.Color.blue()
        )
        embed.add_field(name="Current Timezone", value=current_tz, inline=False)
        embed.add_field(name="Your Current Time", value=now.strftime("%Y-%m-%d %H:%M:%S"), inline=False)
        embed.set_footer(text="Change with: /timezone timezone:<your_timezone>\nExamples: EST, CST, PST, GMT, UTC")
        await interaction.response.send_message(embed=embed, ephemeral=True)
    else:
        # Map common abbreviations to IANA timezone names
        tz_map = {
            # US Timezones
            'EST': 'America/New_York',
            'EDT': 'America/New_York',
            'ET': 'America/New_York',
            'CST': 'America/Chicago',
            'CDT': 'America/Chicago',
            'CT': 'America/Chicago',
            'MST': 'America/Denver',
            'MDT': 'America/Denver',
            'MT': 'America/Denver',
            'PST': 'America/Los_Angeles',
            'PDT': 'America/Los_Angeles',
            'PT': 'America/Los_Angeles',
            # Europe
            'GMT': 'Europe/London',
            'BST': 'Europe/London',
            'CET': 'Europe/Paris',
            'CEST': 'Europe/Paris',
            # Asia
            'JST': 'Asia/Tokyo',
            'KST': 'Asia/Seoul',
            'CST_CHINA': 'Asia/Shanghai',
            # Australia
            'AEST': 'Australia/Sydney',
            'AEDT': 'Australia/Sydney',
            # Universal
            'UTC': 'UTC',
        }
        
        # Convert to uppercase for case-insensitive matching
        tz_upper = timezone.upper()
        tz_to_use = tz_map.get(tz_upper, timezone)
        
        # Set new timezone
        success = await db.set_user_timezone(interaction.user.id, tz_to_use)
        if success:
            tz = pytz.timezone(tz_to_use)
            now = datetime.datetime.now(tz)
            
            display_name = timezone if tz_upper in tz_map else tz_to_use
            
            embed = discord.Embed(
                title="✅ Timezone Updated",
                description=f"Your timezone has been set to **{display_name}**",
                color=discord.Color.green()
            )
            embed.add_field(name="IANA Name", value=tz_to_use, inline=False)
            embed.add_field(name="Your Current Time", value=now.strftime("%Y-%m-%d %H:%M:%S"), inline=False)
            embed.set_footer(text="All deadlines will now be calculated in your timezone")
            await interaction.response.send_message(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(
                f"❌ Invalid timezone: '{timezone}'\n\nSupported abbreviations:\n• EST/ET (East Coast US)\n• CST/CT (Central US)\n• MST/MT (Mountain US)\n• PST/PT (West Coast US)\n• GMT (UK)\n• CET (Central Europe)\n• JST (Japan)\n• UTC (Universal)\n\nOr use IANA format: America/New_York, Europe/London, etc.",
                ephemeral=True
            )

@bot.tree.command(name="help", description="Show all available commands")
async def help_command(interaction: discord.Interaction):
    """Show help."""
    embed = discord.Embed(
        title="🤖 Accountability Bot Commands",
        description="An accountability habit tracker bot",
        color=discord.Color.blurple()
    )
    
    embed.add_field(
        name="📝 Registration",
        value="`/register` - Register as partner or member\n`/link` - Link a partner with a member",
        inline=False
    )
    
    embed.add_field(
        name="📋 Tasks",
        value="`/task_add` - Add a new task (supports specific deadlines & auto-consequence)\n`/tasks` - View tasks\n`/task_complete` - Submit task with proof\n`/task_edit` - Edit existing task (partner)\n`/task_delete` - Delete task (partner)\n`/verify` - Manually verify task (partner)",
        inline=False
    )
    
    embed.add_field(
        name="✅ Approvals (Partner Only)",
        value="`/pending` - View pending completions\n`/approve` - Approve a completion\n`/reject` - Reject a completion",
        inline=False
    )
    
    embed.add_field(
        name="🎁 Rewards",
        value="`/reward_create` - Create a reward\n`/rewards` - View rewards\n`/reward_assign` - Give a reward\n`/reward_edit` - Edit reward (partner)\n`/reward_delete` - Delete reward (partner)",
        inline=False
    )
    
    embed.add_field(
        name="⚠️ Consequences",
        value="`/consequence_create` - Create a consequence\n`/consequences` - View consequences\n`/consequence_assign` - Assign with specific deadline\n`/consequence_assign_random` - Assign random with deadline\n`/consequence_edit` - Edit consequence (partner)\n`/consequence_delete` - Delete consequence (partner)",
        inline=False
    )
    
    embed.add_field(
        name="📊 Stats & Points",
        value="`/points` - Check points balance\n`/stats` - View completion statistics",
        inline=False
    )
    
    embed.add_field(
        name="⏰ Settings",
        value="`/timezone` - Set your timezone for deadline calculations",
        inline=False
    )
    
    await interaction.response.send_message(embed=embed)

# Run the bot
if __name__ == "__main__":
    bot.run(TOKEN)
