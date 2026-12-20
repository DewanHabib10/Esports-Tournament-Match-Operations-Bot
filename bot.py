import os
import csv
import io
import re
import time
import asyncio
import datetime
import discord
from discord import app_commands
from discord.ext import commands

# --- CONFIGURATION ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Missing BOT_TOKEN environment variable. Set it before running bot.py.")

MAX_CHANNELS_PER_CATEGORY = 50
MAX_CHANNELS_PER_SERVER = 500


def format_duration(seconds: float) -> str:
    """Formats elapsed seconds into a readable string like '1m 24.5s'."""
    mins, secs = divmod(seconds, 60)
    if mins >= 1:
        return f"{int(mins)}m {secs:.1f}s"
    return f"{secs:.1f}s"


class CloseMatchDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"close_match:(?P<transcript_id>\d+):(?P<scorer_role_id>\d+)"
):
    """
    Stateless persistent button that stores the transcript channel ID and scorer role ID
    directly in its custom_id so it works across servers and survives bot restarts.
    """
    def __init__(self, transcript_id: int, scorer_role_id: int):
        super().__init__(
            discord.ui.Button(
                label="CLOSE MATCH",
                style=discord.ButtonStyle.danger,
                emoji="🔴",
                custom_id=f"close_match:{transcript_id}:{scorer_role_id}",
            )
        )
        self.transcript_id = transcript_id
        self.scorer_role_id = scorer_role_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ):
        return cls(
            transcript_id=int(match["transcript_id"]),
            scorer_role_id=int(match["scorer_role_id"]),
        )

    async def callback(self, interaction: discord.Interaction):
        is_admin = interaction.user.guild_permissions.administrator
        has_scorer_role = any(role.id == self.scorer_role_id for role in interaction.user.roles)

        if not (is_admin or has_scorer_role):
            await interaction.response.send_message(
                "❌ Access Denied: Only the **Scorer** or an **Admin** can close this match.",
                ephemeral=True
            )
            return

        await interaction.response.send_message("⏳ Generating transcript and closing channel...")

        channel = interaction.channel
        transcript_channel = interaction.guild.get_channel(self.transcript_id)

        if not transcript_channel:
            await interaction.followup.send(
                "❌ **Failure:** The transcript/feedback channel no longer exists! Channel was NOT deleted.",
                ephemeral=True
            )
            return

        try:
            lines = [
                f"TRANSCRIPT FOR: #{channel.name}",
                f"Closed by: {interaction.user} ({interaction.user.id})",
                f"Closed at: {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
                "=" * 65,
                ""
            ]

            async for msg in channel.history(limit=None, oldest_first=True):
                timestamp = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
                content = msg.content or "[Embed / Attachment Only]"
                lines.append(f"[{timestamp}] {msg.author.display_name} ({msg.author}): {content}")
                for attachment in msg.attachments:
                    lines.append(f"    📎 File/Screenshot: {attachment.url}")

            transcript_text = "\n".join(lines)
            file_buffer = io.BytesIO(transcript_text.encode("utf-8"))
            transcript_file = discord.File(fp=file_buffer, filename=f"transcript-{channel.name}.txt")

            log_embed = discord.Embed(
                title="📑 Match Transcript Saved",
                description=f"**Match Channel:** `{channel.name}`\n**Closed By:** {interaction.user.mention}",
                color=0x2B2D31,
                timestamp=datetime.datetime.now(datetime.timezone.utc)
            )
            await transcript_channel.send(embed=log_embed, file=transcript_file)
            await channel.delete(reason=f"Match closed by {interaction.user}")

        except Exception as e:
            await interaction.followup.send(f"❌ **Failed to close/save transcript:** `{e}`", ephemeral=True)


class TournamentBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        self.add_dynamic_items(CloseMatchDynamicButton)
        await self.tree.sync()

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")


bot = TournamentBot()


async def resolve_member_with_fallback(
    guild: discord.Guild,
    raw_id: str,
    role_label: str,
    row_num: int,
    fallback_member: discord.Member,
    warnings: list[str]
) -> discord.Member:
    """
    Resolves a Discord Member from an ID string. Substitutes fallback_member
    and appends a warning if the ID is missing, invalid, or not in the server.
    """
    clean_id = str(raw_id or "").strip().replace("<@", "").replace(">", "").replace("!", "")
    member = None

    if clean_id.isdigit():
        member = guild.get_member(int(clean_id))
        if member is None:
            try:
                member = await guild.fetch_member(int(clean_id))
            except (discord.NotFound, discord.HTTPException):
                member = None

    if member is not None:
        return member

    warnings.append(
        f"⚠️ **Row {row_num} ({role_label}):** User `{raw_id or 'EMPTY'}` not found in server → substituted with {fallback_member.mention}."
    )
    return fallback_member


async def parse_extra_tags(
    guild: discord.Guild,
    raw_tags: str
) -> tuple[str, list[discord.Member | discord.Role], list[str]]:
    """
    Parses comma-separated User IDs, Role IDs, mentions, or plain text from Extra_Tags.
    Returns (formatted_display_text, resolved_targets_for_perms, mention_strings).
    """
    if not raw_tags or not raw_tags.strip():
        return "None", [], []

    display_parts = []
    targets = []
    mentions = []

    for token in raw_tags.split(","):
        item = token.strip()
        if not item:
            continue

        is_role_mention = item.startswith("<@&") and item.endswith(">")
        clean_id = item.replace("<@&", "").replace("<@", "").replace(">", "").replace("!", "")

        if clean_id.isdigit():
            obj_id = int(clean_id)
            if is_role_mention:
                role = guild.get_role(obj_id)
                if role:
                    targets.append(role)
                    mentions.append(role.mention)
                    display_parts.append(role.mention)
                    continue
            else:
                member = guild.get_member(obj_id)
                if member is None:
                    try:
                        member = await guild.fetch_member(obj_id)
                    except (discord.NotFound, discord.HTTPException):
                        member = None

                if member:
                    targets.append(member)
                    mentions.append(member.mention)
                    display_parts.append(member.mention)
                    continue

                role = guild.get_role(obj_id)
                if role:
                    targets.append(role)
                    mentions.append(role.mention)
                    display_parts.append(role.mention)
                    continue

        display_parts.append(item)

    formatted_text = ", ".join(display_parts) if display_parts else "None"
    return formatted_text, targets, mentions


@bot.tree.command(name="upload_matches", description="Create tournament match channels from a CSV file")
@app_commands.describe(
    csv_file="The .csv file exported from your Google Sheet",
    category="Category where match channels will be created (max 50 channels per category)",
    transcript_channel="Channel where transcripts & failure/progress reports will be posted",
    scorer_role="Role allowed to click CLOSE MATCH (Admins are also allowed)",
    default_user="Fallback user/bot added when a player/ref ID is invalid or not in the server",
    extra_tags="Optional global tags (User IDs, Role IDs, @mentions, or text) applied if CSV Extra_Tags is blank",
    extra_msg="Optional global extra message applied if CSV Extra_Msg is blank"
)
async def upload_matches(
    interaction: discord.Interaction,
    csv_file: discord.Attachment,
    category: discord.CategoryChannel,
    transcript_channel: discord.TextChannel,
    scorer_role: discord.Role,
    default_user: discord.Member | None = None,
    extra_tags: str | None = None,
    extra_msg: str | None = None
):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Only Admins can run `/upload_matches`.", ephemeral=True)
        return

    if not csv_file.filename.lower().endswith(".csv"):
        await interaction.response.send_message("❌ Invalid file type. Please upload a `.csv` file.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    start_time = time.monotonic()

    guild = interaction.guild
    fallback_member = default_user or guild.me

    # Read and parse CSV
    try:
        raw_bytes = await csv_file.read()
        text_stream = io.StringIO(raw_bytes.decode("utf-8-sig"))
        reader = csv.DictReader(text_stream)
        rows = list(reader)
    except Exception as e:
        err_msg = f"❌ **Critical Failure reading CSV file:** `{e}`"
        await transcript_channel.send(err_msg)
        await interaction.followup.send(err_msg, ephemeral=True)
        return

    if not rows:
        await interaction.followup.send("❌ The uploaded CSV file has no match rows.", ephemeral=True)
        return

    required_cols = {"Tournament", "Round", "Team1", "Cap1_ID", "Team1_IGNs", "Team2", "Cap2_ID", "Team2_IGNs", "Ref_ID", "Scorer_ID"}
    missing_cols = required_cols - set(reader.fieldnames or [])
    if missing_cols:
        err_msg = f"❌ **CSV Format Error:** Missing required columns: `{', '.join(missing_cols)}`"
        await transcript_channel.send(err_msg)
        await interaction.followup.send(err_msg, ephemeral=True)
        return

    # Check initial capacity before starting
    cat_slots_left = MAX_CHANNELS_PER_CATEGORY - len(category.channels)
    server_slots_left = MAX_CHANNELS_PER_SERVER - len(guild.channels)

    if cat_slots_left <= 0:
        err_msg = (
            f"🛑 **Stopped Immediately (0s):** Category **{category.name}** is already full "
            f"(`{len(category.channels)}/{MAX_CHANNELS_PER_CATEGORY}` channels). Pick a new category and re-run."
        )
        await transcript_channel.send(err_msg)
        await interaction.followup.send(err_msg, ephemeral=True)
        return

    if server_slots_left <= 0:
        err_msg = (
            f"🛑 **Stopped Immediately (0s):** Server **{guild.name}** has reached the maximum "
            f"`{MAX_CHANNELS_PER_SERVER}` channel limit. Delete old channels first."
        )
        await transcript_channel.send(err_msg)
        await interaction.followup.send(err_msg, ephemeral=True)
        return

    created_count = 0
    failed_rows = []
    warnings = []
    stop_reason = None
    stopped_at_row = None

    player_ref_perms = discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        attach_files=True,
        read_message_history=True
    )

    for idx, row in enumerate(rows, start=2):  # Row 1 = Headers, data starts at Row 2
        team1 = (row.get("Team1") or "Team 1").strip()
        team2 = (row.get("Team2") or "Team 2").strip()

        # Live capacity guard before creating each channel
        if len(category.channels) >= MAX_CHANNELS_PER_CATEGORY:
            stop_reason = (
                f"Category **{category.name}** reached Discord's limit of **{MAX_CHANNELS_PER_CATEGORY} channels**."
            )
            stopped_at_row = f"Row {idx} (`{team1} vs {team2}`)"
            break

        if len(guild.channels) >= MAX_CHANNELS_PER_SERVER:
            stop_reason = (
                f"Server **{guild.name}** reached Discord's maximum limit of **{MAX_CHANNELS_PER_SERVER} total channels**."
            )
            stopped_at_row = f"Row {idx} (`{team1} vs {team2}`)"
            break

        try:
            tournament = (row.get("Tournament") or "TOURNAMENT").strip()
            round_info = (row.get("Round") or f"MATCH {idx - 1}").strip()

            cap1 = await resolve_member_with_fallback(guild, row.get("Cap1_ID"), f"{team1} Captain", idx, fallback_member, warnings)
            cap2 = await resolve_member_with_fallback(guild, row.get("Cap2_ID"), f"{team2} Captain", idx, fallback_member, warnings)
            referee = await resolve_member_with_fallback(guild, row.get("Ref_ID"), "Referee", idx, fallback_member, warnings)
            scorer = await resolve_member_with_fallback(guild, row.get("Scorer_ID"), "Scorer", idx, fallback_member, warnings)

            # Resolve optional Extra_Tags (CSV overrides command argument if present)
            raw_extra_tags = (row.get("Extra_Tags") or "").strip() or (extra_tags or "").strip()
            extra_tags_display, extra_tag_targets, extra_tag_mentions = await parse_extra_tags(guild, raw_extra_tags)

            # Resolve optional Extra_Msg (CSV overrides command argument if present)
            final_extra_msg = (row.get("Extra_Msg") or "").strip() or (extra_msg or "").strip()

            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                guild.me: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    attach_files=True,
                    embed_links=True,
                    manage_channels=True
                ),
                scorer_role: player_ref_perms,
            }

            unique_members = list({m.id: m for m in [cap1, cap2, referee, scorer]}.values())
            for member in unique_members:
                overwrites[member] = player_ref_perms

            for target in extra_tag_targets:
                overwrites[target] = player_ref_perms

            safe_name = f"{team1}-vs-{team2}".lower().replace(" ", "-")[:90]
            match_channel = await guild.create_text_channel(
                name=safe_name,
                category=category,
                overwrites=overwrites
            )

            t1_igns = "\n".join([f"👤 {ign.strip()}" for ign in (row.get("Team1_IGNs") or "").split(",") if ign.strip()]) or "👤 TBD"
            t2_igns = "\n".join([f"👤 {ign.strip()}" for ign in (row.get("Team2_IGNs") or "").split(",") if ign.strip()]) or "👤 TBD"

            match_time = (row.get("Match_Time") or "7:00 PM IST").strip()
            report_time = (row.get("Report_Time") or "6:40 PM").strip()
            toss_time = (row.get("Toss_Time") or "6:50 PM").strip()
            lobby_time = (row.get("Lobby_Time") or "6:55 PM").strip()
            dq_time = (row.get("DQ_Time") or "7:10 PM").strip()

            embed = discord.Embed(
                title=f"🏆 {tournament.upper()}",
                description=f"**{round_info.upper()}**",
                color=0x2B2D31,
                timestamp=datetime.datetime.now(datetime.timezone.utc)
            )
            embed.add_field(name=f"🟣 {team1}", value=f"{cap1.mention}\n\n{t1_igns}", inline=True)
            embed.add_field(name=f"🟠 {team2}", value=f"{cap2.mention}\n\n{t2_igns}", inline=True)

            schedule_text = (
                f"**Match Time :** `{match_time}`\n"
                f"**Reporting Time :** `{report_time}`\n"
                f"**Toss Time :** `{toss_time}`\n"
                f"**Lobby Code Time :** `{lobby_time}`\n"
                f"**Match Start Time :** `{match_time}`\n\n"
                f"⏳ **GRACE PERIOD** `10 Minutes`\n"
                f"┃ 🚫 **DQ after:** `{dq_time}`\n\n"
                f"**Failure to report within match time will result in Point Loss / DQ from the Open Qualifiers.**"
            )
            embed.add_field(name="📋 MATCH INFORMATION", value=schedule_text, inline=False)

            officials_text = (
                f"🧑‍⚖️ **Referee:** {referee.mention}\n"
                f"🎯 **Scorer:** {scorer.mention}\n\n"
                f"🏷️ **EXTRA TAGS**\n{extra_tags_display}"
            )
            if final_extra_msg:
                officials_text += f"\n\n📢 **EXTRA MESSAGE**\n{final_extra_msg}"

            embed.add_field(name="👥 OFFICIALS", value=officials_text, inline=False)
            embed.set_footer(text=f"{tournament.upper()} • {round_info.upper()}")

            view = discord.ui.View(timeout=None)
            view.add_item(CloseMatchDynamicButton(transcript_channel.id, scorer_role.id))

            all_mentions = list(dict.fromkeys([m.mention for m in unique_members] + extra_tag_mentions))
            ping_line = " ".join(all_mentions)

            await match_channel.send(content=ping_line, embed=embed, view=view)

            created_count += 1
            await asyncio.sleep(1.5)

        except discord.HTTPException as http_err:
            if http_err.code in (30013, 50035) or "Maximum number of channels" in str(http_err):
                stop_reason = f"Discord API Channel Limit Hit (`{http_err.text}`)."
                stopped_at_row = f"Row {idx} (`{team1} vs {team2}`)"
                break
            failed_rows.append(f"❌ **Row {idx} ({team1} vs {team2}):** `{http_err}`")

        except Exception as e:
            failed_rows.append(f"❌ **Row {idx} ({team1} vs {team2}):** `{e}`")

    elapsed_str = format_duration(time.monotonic() - start_time)

    status_header = (
        f"### 🛑 CSV Match Import Stopped Early (`{csv_file.filename}`)"
        if stop_reason
        else f"### 📊 CSV Match Import Complete (`{csv_file.filename}`)"
    )

    report_lines = [
        status_header,
        f"**Run by:** {interaction.user.mention} | **Category:** {category.name}",
        f"⏱️ **Total Time Worked:** `{elapsed_str}`",
        f"✅ **Channels Created:** `{created_count} / {len(rows)}`",
        f"📦 **Category Usage:** `{len(category.channels)}/{MAX_CHANNELS_PER_CATEGORY}` | **Server Usage:** `{len(guild.channels)}/{MAX_CHANNELS_PER_SERVER}`"
    ]

    if stop_reason:
        remaining_count = len(rows) - created_count
        report_lines.append(
            f"\n**🚨 Stop Reason:** {stop_reason}\n"
            f"📍 **Stopped At:** {stopped_at_row}\n"
            f"📋 **Remaining Uncreated Matches:** `{remaining_count}` (Start your next CSV from **{stopped_at_row.split(' ')[0]} {stopped_at_row.split(' ')[1]}** in a new category)."
        )

    if failed_rows:
        report_lines.append("\n**❌ Row Errors (Channel Not Created):**\n" + "\n".join(failed_rows))

    if warnings:
        report_lines.append("\n**⚠️ Fallback Substitutions (Default User Added):**\n" + "\n".join(warnings))

    full_report = "\n".join(report_lines)

    if len(full_report) > 1900:
        log_bytes = full_report.encode("utf-8")
        await transcript_channel.send(
            f"📊 **CSV Match Import Report** (Worked for `{elapsed_str}` | Created `{created_count}/{len(rows)}`):",
            file=discord.File(io.BytesIO(log_bytes), filename="import-feedback-report.txt")
        )
    else:
        await transcript_channel.send(full_report)

    ephemeral_summary = (
        f"{'🛑 **Stopped early**' if stop_reason else '✅ **Finished**'} after **`{elapsed_str}`** — "
        f"created **`{created_count}/{len(rows)}`** channels. Full report posted in {transcript_channel.mention}."
    )
    await interaction.followup.send(ephemeral_summary, ephemeral=True)


bot.run(BOT_TOKEN)