# Accountability Discord Bot - Render Deployment

A Discord bot for accountability-based habit tracking with tasks, rewards, consequences, and points.

## Features

- **Roles**: Partner and member user types with automatic Discord role assignment
- **Tasks**: Create daily/weekly/custom recurring tasks with point rewards and optional deadlines
- **Advanced Scheduling**: Tasks can repeat on specific days/times (e.g., Mon/Wed/Fri at 6:00 AM)
- **Points System**: Earn points by completing tasks, lose points for missed deadlines
- **Rewards & Consequences**: Create templates and assign to members
- **Auto-Consequences**: Link consequences to tasks or point thresholds for automatic assignment
- **Random Consequences**: Assign random consequence from your pool
- **Image Proof Required**: Members must attach photos for task/consequence completion
- **Approval System**: Partners review and approve/reject submissions
- **Deadline Tracking**: Auto-deduct points for missed deadlines, double penalties for late consequences
- **Point Refunds**: Late submissions refund penalties when approved
- **Real-time Notifications**: DM alerts for completions, assignments, and deadline misses
- **Statistics**: View completion graphs and progress
- **Management Tools**: Delete tasks/rewards/consequences/thresholds as needed

## Deploy to Render (Free 24/7 Hosting)

### Step 1: Get Your Discord Bot Token

1. Go to https://discord.com/developers/applications
2. Create a "New Application" → Give it a name
3. Go to the "Bot" tab → Click "Add Bot"
4. **Enable these Intents** (under "Privileged Gateway Intents"):
   - ✅ Server Members Intent
   - ✅ Message Content Intent
5. Click "Reset Token" → Copy the token (you'll need this later)
6. Go to "OAuth2" → "URL Generator":
   - Scopes: Select `bot` and `applications.commands`
   - Bot Permissions: Select "Administrator" (or minimum: Send Messages, Embed Links, Attach Files, Use Slash Commands)
7. Copy the generated URL and open it to invite the bot to your Discord server

### Step 2: Deploy to Render

1. **Sign up for Render**
   - Go to https://render.com
   - Click "Get Started for Free"
   - Sign up with your GitHub account

2. **Connect This Repository to GitHub**
   - Push this code to a new GitHub repository (public or private)
   - Or fork/copy this repository to your GitHub account

3. **Create a Background Worker on Render**
   - In Render dashboard, click "New +" → "Background Worker"
   - Connect your GitHub repository
   - Configure:
     - **Name**: `accountability-bot` (or any name you prefer)
     - **Environment**: `Python 3`
     - **Build Command**: `pip install -r requirements.txt`
     - **Start Command**: `python bot.py`
     - **Instance Type**: `Free`

4. **Add Environment Variable**
   - Scroll to "Environment Variables" section
   - Click "Add Environment Variable"
   - **Key**: `DISCORD_TOKEN`
   - **Value**: Paste your Discord bot token from Step 1
   - Click "Save"

5. **Deploy**
   - Click "Create Background Worker"
   - Render will build and deploy your bot automatically
   - Check the "Logs" tab - you should see:
     ```
     Synced 31 command(s)
     <BotName>#1234 is now online!
     ```

🎉 **Your bot is now running 24/7!**

## Using the Bot

### Getting Started

1. In your Discord server, type `/register`
   - Partner users select "Partner"
   - Member users select "Member"
   - The bot will automatically assign you a "Partner" or "Member" Discord role if it exists in your server

2. Link a relationship: `/link member:@username`

3. View all commands: `/help`

### All Commands (31 Total)

#### Registration & Setup
- `/register role:<Partner|Member>` - Register with the bot
- `/link member:@user` - Link partner with member

#### Task Management (Partner Only)
- `/task_add member:@user title:"..." description:"..." frequency:<daily|weekly|custom> [points] [deadline_hours] [recurring] [days_of_week] [time_of_day] [interval_hours]` - Create a task
  - Example: `frequency:Weekly recurring:True days_of_week:"Mon,Wed,Fri" time_of_day:"06:00"` for recurring Mon/Wed/Fri at 6 AM
- `/tasks [member:@user]` - View tasks (partner views member's, member views own)
- `/task_delete task_id:<id>` - Delete a task permanently
- `/task_link_consequence task_id:<id> consequence_id:<id>` - Auto-assign consequence when task deadline is missed

#### Task Completion (Member Only)
- `/task_complete task_id:<id> proof:<image>` - Submit task completion with image proof

#### Rewards (Partner Creates, Members View)
- `/reward_create title:"..." description:"..." [cost]` - Create reward template (partner)
- `/rewards` - View available rewards
- `/reward_assign member:@user reward_id:<id> [reason]` - Assign reward to member (partner)
- `/reward_delete reward_id:<id>` - Delete reward template (partner)

#### Consequences (Partner Creates, Members View)
- `/consequence_create title:"..." description:"..."` - Create consequence template (partner)
- `/consequences` - View available consequences
- `/consequence_assign member:@user consequence_id:<id> [reason] [deadline_hours] [point_penalty]` - Assign consequence (partner)
- `/consequence_assign_random member:@user [reason] [deadline_hours] [point_penalty]` - Assign random consequence (partner)
- `/consequence_delete consequence_id:<id>` - Delete consequence template (partner)
- `/consequences_active` - View your active consequences (member)

#### Consequence Completion (Member Only)
- `/consequence_complete assignment_id:<id> proof:<image>` - Submit consequence proof

#### Auto-Consequence System (Partner Only)
- `/threshold_create threshold_points:<points> consequence_id:<id> [member:@user]` - Auto-assign consequence when points drop below threshold
- `/thresholds` - View all your point thresholds
- `/threshold_delete threshold_id:<id>` - Delete a point threshold

#### Approval & Review (Partner Only)
- `/approve completion_id:<id>` - Approve task completion
- `/reject completion_id:<id> [reason]` - Reject task completion
- `/consequence_approve assignment_id:<id>` - Approve consequence completion
- `/consequence_reject assignment_id:<id> [reason]` - Reject consequence (member must resubmit)
- `/consequence_cancel assignment_id:<id> [reason]` - Cancel consequence (no resubmission required)
- `/pending` - View all pending task completions
- `/verify` - View pending consequence completions

#### Points & Stats
- `/points` - Check your points and affordable rewards
- `/stats [days]` - View completion statistics with graphs

#### Help
- `/help` - Show all available commands

## Important Notes

### Database Persistence
✅ **This bot now uses Render Disks for persistent storage!**

The `render.yaml` file configures a 1GB persistent disk at `/data` that keeps your database between deployments.

**On first deployment:**
1. Render will automatically create the persistent disk
2. Your database will be stored at `/data/accountability.db`
3. All data (users, tasks, rewards, consequences) will persist across redeploys

**Free tier note:** Render's free tier includes persistent disks, but the service may spin down after 15 minutes of inactivity. When it spins back up, your data will still be there!

**Manual deployment** (if not using render.yaml):
- In Render dashboard, go to your service settings
- Click "Disks" tab
- Add a new disk: Name=`accountability-data`, Mount Path=`/data`, Size=`1GB`
- Redeploy the service

### Updating the Bot
Every time you push code changes to GitHub, Render will automatically redeploy your bot.

### Viewing Logs
- Go to your Render dashboard
- Click on your background worker
- View the "Logs" tab for real-time output

## Troubleshooting

**Bot not starting?**
- Check Render logs for errors
- Verify `DISCORD_TOKEN` environment variable is set correctly
- Ensure Discord intents are enabled in Developer Portal

**Bot not responding to commands?**
- Make sure you invited the bot to your server with correct permissions
- Check that commands have synced (see "Synced X command(s)" in logs)
- Try waiting a few minutes for Discord to propagate slash commands

**Database resets frequently?**
- This is normal on Render's free tier
- Consider upgrading to paid plan or using external database

## Support

For issues or questions, check the bot logs on Render or review your Discord Developer Portal settings.

## Tech Stack

- Python 3.11
- discord.py
- SQLite (ephemeral on free tier)
- matplotlib (for stats graphs)
