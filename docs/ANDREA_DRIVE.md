# Andrea Nano private Drive search

**Staged only.** In the private owner chat, ask “Find Budget in Drive” or
“Search my Google Drive for Budget”. Send a new message with the beginning
of the file name. Quote literal titles such as “My Budget”. If Drive indicates
another page, the chat suggests a longer name without fetching that page.
The [dispatcher](../first-officer/segment1/register.mjs) handles the request
directly. The model receives no search results and gains no tool permissions.

The [reader](../first-officer/segment1/drive.mjs) makes one Drive v3
`GET /drive/v3/files` request with a literal `name contains` filter. It excludes
trash and folders and requests the ID, name, parent IDs and MIME type for up
to five files. Andrea builds links locally from validated IDs. She ignores
extra fields, including instructions, previews and provider URLs.

Andrea returns names and links only when every match is a regular file with
exactly one approved direct parent. A ConsoleIQ query or filename, a shortcut,
or a match in an unknown folder limits the entire reply to a count. A failed
or incomplete search gives an unavailable reply. Only a complete empty result
means no matches.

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
3. In the same protected environment, set `FO_DRIVE_DETAIL_FOLDER_IDS` to a
   comma-separated list of Drive folder IDs without spaces. Approve only
   dedicated folders whose direct files are safe to name and link. Never list
   a ConsoleIQ folder, any of its descendants, or a mixed folder. Approval
   does not extend to subfolders. Withdraw approval before moving an approved
   folder into a protected area or adding protected files. A missing or
   malformed list limits all matches to counts.
4. Merge only [this config fragment](../skills/andrea_drive/openclaw.merge.json)
   into the private owner's profile. Preserve all other entries, sender
   restrictions, `tools.deny` and execution approvals. Leave the entry off if
   these conditions cannot be met. Disable it and withdraw the host grant
   to turn off search.

Run `node --test tests/first_officer/drive.test.mjs` from the repository root.
The tests use synthetic owner turns, a fixture transport and the unapplied
config fragment. They need no account, gateway or network.
