# Andrea Nano private Drive search

**Staged only.** In the private owner chat, ask “Find Budget in Drive” or
“Search my Google Drive for Budget”. Use the beginning of the file name.
The [dispatcher](../first-officer/segment1/register.mjs) handles the request
directly. The model receives no search results and gains no tool permissions.

The [reader](../first-officer/segment1/drive.mjs) makes one Drive v3
`GET /drive/v3/files` request with a literal `name contains` filter. It excludes
trash and folders and requests only IDs and names for up to five files.
Andrea builds the links locally from validated IDs. She ignores extra fields,
including instructions, previews and provider URLs. A ConsoleIQ query or match
limits the whole reply to a count. A failed or incomplete search gives an
unavailable reply. Only a complete empty result means no matches.

## Unapplied wiring

1. Include the staged Segment 1 module in the regular bobserver owner release.
   Place the [skill text](../skills/andrea_drive/SKILL.md) in the trusted
   private owner's `andrea_drive/` skill directory. The skill explains the
   dispatcher and has no executable entry point.
2. The host must bind `FO_DRIVE_OWNER` to Jeff's numeric Telegram ID and supply
   `FO_DRIVE_METADATA_TOKEN` to the gateway from its protected service environment.
   Use a short-lived Google OAuth access token for Jeff with only
   `https://www.googleapis.com/auth/drive.metadata.readonly`. Keep credentials
   out of OpenClaw JSON, prompts, command lines and logs. The host owns renewal.
   A missing or expired token leaves Drive unavailable.
3. Merge only [this config fragment](../skills/andrea_drive/openclaw.merge.json)
   into the private owner's profile. Preserve all other entries, sender
   restrictions, `tools.deny` and execution approvals. Leave the entry off if
   these conditions cannot be met. Disable it and withdraw the host grant
   to turn off search.

Run `node --test tests/first_officer/drive.test.mjs` from the repository root.
The tests use synthetic owner turns, a fixture transport and the unapplied
config fragment. They need no account, gateway or network.
