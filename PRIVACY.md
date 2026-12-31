# Privacy

PS5 Remote Play MCP runs on your computer. The project has no server, no account and no telemetry; its author
receives nothing from your use of it.

## Where data goes

| Data | Goes to | Why |
|---|---|---|
| Screenshots of the PS5, tool results | Your MCP client and the provider of the model it uses | The agent has to see the screen |
| PSN sign-in | Sony, on Sony's own page; the request carries the app identifier of Sony's Remote Play app | To link this computer to the console |
| Video stream, button presses | Between your computer and the PS5 on your network | Remote Play |
| Package download | PyPI, through `uvx` | Installation and updates |

**A screenshot contains everything on the screen**: messages, friends, your PSN name, e-mail, wallet balance.
How long it is kept and whether it is used for training depends on your model provider and client. The server
does not detect or blur private information.

If no sign-in window can be opened, the sign-in happens in the chat. The one-time code from Sony, your PSN name
and the PIN then also pass through the conversation. Your PSN password never does: you type it on Sony's page.

## What is stored on your computer

In `~/.config/ps5-remoteplay-mcp`, or the folder set in `PS5_CONFIG_DIR`:

| File | Contents |
|---|---|
| `profiles.json` | PSN account name and ID, and the keys that link this computer to the console. Not encrypted |
| `console.json` | Address, name and MAC address of the console |
| `daemon.token` | The key local programs need to use the daemon. Not encrypted |
| `console.first_session` | Empty. Exists between linking with the PIN and the first session |
| `daemon.stop` | A random mark of the last stop, no personal data |
| `daemon.log` | Connection events and errors; may contain local addresses and your PSN name |

Version 0.2.2 and older could put credentials into `~/.pyremoteplay/.profile.json` instead.

The server does not save screenshots; the `snapshot` command saves one where you ask. Your MCP client may keep
them in its conversation history.

## Deleting your data

Stop the daemon with `uvx ps5-remoteplay-mcp stop` and delete the folder above. Conversations are deleted in your
client and with your model provider. The [reference](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#uninstall)
describes the complete uninstall.
