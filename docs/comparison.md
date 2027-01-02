# PS5 Remote Play MCP and other tools

Checked on January 2, 2027 against PS5 Remote Play MCP 0.3.0, from docs and code. We did not run the other tools, and we make PS5 Remote Play MCP.

✓ yes · — no · **Opt-in:** off until you turn it on · **Not found:** we looked and found nothing

**What sets PS5 Remote Play MCP apart:** without extra settings, a gamepad connected to the computer takes over from the agent. After the first session, each new one needs your permission, with [limitations](#limits-of-ps5-remote-play-mcp). Every input says whether it was sent, or that this is unknown, and a sequence can stop at the first step without the expected change on the screen.

**Where others are ahead:** ps5-agent-remote types text directly and reads your library and the store. psconnector was tried with a real console from macOS and is read-only by default. ludus-ps5 publishes success rates and blocks purchases in code.

**Two kinds of controller.** A gamepad connected to the *computer* takes over from our agent, and the session stays open. The *PS5's own controller* cannot be used next to our session: pick it up, and the console ends the session. The tables below are about the first kind.

## Which tool to choose

| Choose | When |
|---|---|
| **PS5 Remote Play MCP** | You want an agent for menus, settings and slow tasks, and a gamepad at hand to take over. Tried with a real PS5 from Windows 11 only |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | The agent should type, look up your games and store prices, or you want a remote in the browser |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | You have a Mac, or want to play in the same app |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | You use Linux and want published success rates |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | You use the Homie hub and want ready flows for search and YouTube |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | The agent should learn menu routes and stop on unknown screens |
| [gta-player](https://github.com/FTPAiYT/gta-player) | You want an agent for GTA |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | You want an agent for Plants vs. Zombies: Replanted |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | You have a PS4 |
| [chiaki-ng](https://github.com/chiaki-ng/chiaki-ng) | You want to play yourself, without an agent |

## PS5 Remote Play MCP vs. ps5-agent-remote

It is the closest to ours by design. Both are MCP servers that see a stock PS5 over Remote Play and press its buttons. They differ in who starts, how a result is checked, and what the agent can reach.

|  | PS5 Remote Play MCP | [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) |
|---|---|---|
| Start a session | **Each one after the first needs your per&shy;mission, with [limita&shy;tions](#limits-of-ps5-remote-play-mcp)** | [Any call that needs the console opens one](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/06-http-api.md#L7) |
| Take over | **Touch a gamepad on the com&shy;puter. The agent waits until it has been idle for 2 seconds** | [Press a button on its web page. That cancels what the agent is doing](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/06-http-api.md#L48) |
| After a session is lost | **Short connec&shy;tion drops are handled auto&shy;matic&shy;ally, up to two minutes. After you pick up the PS5's own con&shy;troller, a new one needs your per&shy;mission again** | [The next input opens a new one. Its docs do not mention the PS5's own controller](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/server.py#L248) |
| Check a series of presses | **Up to 20 steps that the agent chooses, in any menu that stands still** | [One fixed route of two presses that opens Terraria. You start it on the web page](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L155) |
| What is checked | **After each step: did the chosen area change, or stay the same, as the agent expected?** | [Before each press: did the agent recog&shy;nize the right screen within 8 seconds, and is the picture still the same? At the end: is Terraria running?](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L177) |
| What the check cannot do | **It does not know what the picture means** | [The agent must recog&shy;nize the screen; the server only compares pictures](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L179) |
| How that was tested | **A short sequence on a real PS5; stopping on a simu&shy;lated console only** | [Synthetic tests only](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L158) |
| Pictures of a move | **One in the answer, after it. A separate `snapshot` call works during it, tried in simu&shy;lation only** | [Up to 12 during it and one after, in one answer](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/06-http-api.md#L27) |
| Type text | **Key by key on the on-screen keyboard** | [✓ straight into the open text field](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/06-http-api.md#L29) |
| Library, store prices | **—** | [✓ after a PSN sign-in](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/02-ps5-setup.md#L45) |
| Name of the running game | **In the `status` answer; not yet checked on a real PS5** | [In the status line that comes with each look](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L68) |
| User interface | **A window with the picture, without con&shy;trols** | [A web page with the picture, con&shy;troller, library and store](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/04-using-the-remote.md#L5) |
| Read-only mode | **Opt-in: no input tools, and input is re&shy;fused** | [No switch found; tools are marked for your client](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L79) |
| Purchases | **The agent is told not to buy unless you asked for exactly that. The server does not block it** | [The agent is told to stop before every payment and ask you. The server does not block it](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L99) |
| Tried with a real PS5 | **One PS5, from Windows 11; some parts only simu&shy;lated** | [Shown with one. Its auto&shy;mated tests use a fake one, and setup on a clean computer is untested](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L119) |
| Link to the PS5 | **A modified copy of pyremote&shy;play** | [The library of chiaki-ng, with a small layer of its own](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L85) |
| Install | **One command with uv, one to add it to your client** | [A ZIP with a guided setup, one command for the agent](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L63) |

**Two ways to check.** Their tool for this is `ps5_assist`, ours is `checked_sequence`. `ps5_assist` is narrow and strict: it asks the agent what it sees before every press, and it ends at the first doubt. After a request for it, the agent's other input tools stay off until the server restarts. `checked_sequence` is general: it runs several presses without asking the model in between, but it only notices that pixels changed. A moving background gets in the way of both.

**Choose PS5 Remote Play MCP** if you want to permit each session, take over with a gamepad, or check a series of presses in different menus. **Choose ps5-agent-remote** if the agent should type a lot, look up games and prices, or get several pictures of one move, or if you want a remote in the browser.

## How you stay in control

|  | A new session | You take over with |
|---|---|---|
| **PS5 Remote Play MCP** | **Needs your permission after the first** | **A gamepad on the PC** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Opens by itself](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/06-http-api.md#L7) | [Its web page](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/server.py#L412) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [You open it in the app](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L44) | [A controller, source build only](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/docs/decisions/0006-embedded-pocketbox.md#L198) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [The agent opens it](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/README.md#L11) | [A gamepad, opt-in](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/crates/ludusd/src/owner.rs#L9) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [Opens with a command](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/internal/console/console.go#L326) | Not found |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [You open it in Chiaki](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/AGENT_SETUP.md#L89) | [F8 key](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/README.md#L13) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [A tool starts Chiaki](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/skills/chiaki-bridge/SKILL.md#L265) | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [The agent opens it](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/README.md#L107) | Not found |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [You open it in Chiaki](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/bridge/README.md#L45) | [A gamepad, opt-in](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/bridge/README.md#L51) |

|  | Read-only mode | Automatic input release |
|---|---|---|
| **PS5 Remote Play MCP** | **Opt-in** | **When each input ends, 10 seconds at most, or when the client closes** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Hints only](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L50) | [When timed steps end](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/server.py#L553) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [By default](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L110) | [When a macro ends](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/crates/psconnector-view/src/session.rs#L464) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [While paused](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/crates/ludus-proto/src/command.rs#L38) | [Timed presses](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/crates/ludus-pad/src/uinput.rs#L210) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | Not found | [Timed presses](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/ps5/takion/feedbacksender.go#L20) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | Not found | [✓ by a watchdog](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/player.py#L69) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | Not found | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | Not found | [Sticks only](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L292) |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [By default](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/mcp_server.py#L48) | [After half a second](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/docs/IPC_PROTOCOL.md#L55) |

## Action feedback and verification

|  | After a press it says | Checks the result |
|---|---|---|
| **PS5 Remote Play MCP** | **Sent, not sent, stopped or unknown** | **✓ stops at a failed step; the stop was tried in simulation only** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Done, failed or stopped](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/mcp_server.py#L259) | [Sends a picture; checks one fixed route](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L179) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [OK or error](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/docs/reference/command-port.md#L4) | [Scripts can read the screen](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L8) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [Visible effect or none](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/crates/ludusd/src/effect.rs#L2) | [✓ after each action](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/crates/ludusd/src/effect.rs#L1) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [Debug log only](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/ps5/session/pacing.go#L174) | [✓ inside the tool](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L110) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [Log only](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/player.py#L110) | [Sends new frames](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/server.py#L52) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [Press started, ended](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_remote_gateway.py#L1790) | [In learned tasks](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_remote_gateway.py#L1769) |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [Button or error](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L278) | [Asks the agent to look](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L421) |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [OK or error](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/docs/IPC_PROTOCOL.md#L61) | [Cursor moves](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/control/grid_servo.py#L119) |

## What it can do

|  | Types text | Library, store |
|---|---|---|
| **PS5 Remote Play MCP** | **Key by key** | **—** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Straight into the field](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L43) | [Both](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L47) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | Not found | Not found |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [Key by key](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/harness/src/ludus/tool_specs.py#L23) | Not found |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [Key by key](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L88) | [Library](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L16) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | Not found | Not found |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | Not found | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | Not found | Not found |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | Not found | [Own trophy list](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/mcp_server.py#L60) |

|  | Input execution | User interface |
|---|---|---|
| **PS5 Remote Play MCP** | **Timed steps, one picture in the answer** | **A window with the picture** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Timed steps, pictures during them](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/03-agents.md#L137) | [Web page with a controller](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/docs/04-using-the-remote.md#L9) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [Scripts that read the screen](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L8) | [Desktop app for playing](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L5) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [Lists of actions, macros](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/harness/src/ludus/tool_specs.py#L42) | [Android app](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/README.md#L83) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [Buttons paced by the picture](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L111) | [Settings in the Homie hub](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L76) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [Code that the agent writes](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/server.py#L34) | [Chiaki and a message window](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/README.md#L11) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [Learned routes](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_mcp_server.py#L496) | [Chiaki](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_mcp_server.py#L319) |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [One button or stick at a time](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L371) | [No window](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/README.md#L3) |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [A local loop, 20 to 30 times a second](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/README.md#L9) | [Chiaki](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/README.md#L6) |

## What you need

|  | Works as | Install |
|---|---|---|
| **PS5 Remote Play MCP** | **MCP server** | **One command, with uv** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [MCP server](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L35) | [ZIP with guided setup](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L65) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [App with an MCP server](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L104) | [Download a release](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L31) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [Its own agent](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/README.md#L7) | [From source](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/README.md#L76) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [MCP plugin of the Homie hub](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L4) | [In the Homie admin](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L49) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [Its own player, with Codex](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/play.py#L1) | [ZIP and a start file](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/README.md#L26) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [MCP server](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_mcp_server.py#L3) | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [MCP server](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/README.md#L20) | [Clone and pip install](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/README.md#L47) |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [MCP server, no single buttons](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/mcp_server.py#L1) | [Build from source](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/docs/RUNBOOK.md#L8) |

The number of tools shows how each project divides its work, not how good it is: one tool may press one button or play a whole list.

|  | MCP tools | What they cover |
|---|---|---|
| **PS5 Remote Play MCP** | **18; 6 in read-only mode** | **Input, pictures, session, linking** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [10](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/mcp_server.py#L168) | [Input, pictures, text, power, library, store](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/mcp_server.py#L168) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [33](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/crates/psconnector-mcp/src/main.rs#L324) | [Input, pictures, scripts, settings, game notes](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/crates/psconnector-mcp/src/main.rs#L324) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [No MCP server](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/harness/src/ludus/tool_specs.py#L6) | [Its own agent has its own tools](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/harness/src/ludus/tool_specs.py#L6) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [16](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/internal/tools/tools.go#L49) | [Input, pictures, apps, search, linking](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/internal/tools/tools.go#L49) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [7, for its own player](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/server.py#L48) | [Input, pictures, code, notes](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/agent/server.py#L48) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [20](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_mcp_server.py#L224) | [Input, pictures, learned tasks](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/scripts/chiaki_mcp_server.py#L224) |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [7](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L330) | [Input, pictures, session](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/ps4_mcp.py#L330) |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [14](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/mcp_server.py#L180) | [Ready profiles, trophies, cards](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/src/pvz_agent/mcp_server.py#L180) |

|  | Runs on | Tried with a real console |
|---|---|---|
| **PS5 Remote Play MCP** | **Windows 11; macOS and Linux, tested with a simulated console only** | **One PS5, from Windows 11; some parts only simulated** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [Windows 10, 11](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L62) | [Shown with a PS5; no automatic tests on one](https://github.com/Jeff-Kazzee/ps5-agent-remote/blob/781b1327fe90825f918886f4fdcbed4edef01491/README.md#L119) |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [macOS, Windows](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/README.md#L3) | [From macOS; Windows through automated tests](https://github.com/loykin/psconnector/blob/3cd821c372d84e3acb35417b5d9008361a68568a/docs/architecture/overview.md#L73) |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [Linux](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/docs/WINDOWS.md#L19) | [✓ one PS5, with success rates](https://github.com/GabryXnLab/ludus-ps5/blob/5cb3d8d0369584af77c653be5cb1f242d4f108d6/README.md#L20) |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [macOS, Linux](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/README.md#L161) | [PS5 Pro](https://github.com/devXpro/homie-ps5/blob/30a3da714736cb2469b1142579bc2c64428639fa/docs/CALIBRATION.md#L1) |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [Windows](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/README.md#L17) | [On the author's PC, one game](https://github.com/FTPAiYT/gta-player/blob/c83f765fa09c5613607b3ddec41458eeec2dd62c/KNOWN_LIMITATIONS.md#L17) |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [Linux](https://github.com/oups75/chiaki-hermes-bridge/blob/72a47f4f384440126096157e4103a58657769efd/skills/chiaki-bridge/SKILL.md#L327) | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [macOS, Linux, Windows](https://github.com/SirHumza/ps4-mcp/blob/5b566f0a4dfc901acedeefbe91bcd6a14712467b/README.md#L3) | Not found |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [Mac with Apple silicon](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/bridge/README.md#L3) | [No data](https://github.com/Yanamilatte/pvz-ps5-agent/blob/0b2722304638e4d4a1920160da1e6b8b0c07bab4/README.md#L20) |

## What we measured

One real PS5, one particular menu, December 30, 2026, a release candidate of 0.3.0, the console on a network cable. **100 of 100 presses changed the picture, and 0 of 20 checks without a press did.** We compared pictures before and after each press.

**A changed picture does not prove that the press did the right thing.** The test shows that presses arrived and became visible in this menu. It says nothing about other menus, games, or whether an agent reaches its goal.

From the call to the answer with a new picture it took 848 ms (median) and 907 ms (95th percentile). That includes 400 ms of waiting on purpose, and no model or MCP client took part. Two earlier runs do not count, because the screen moved by itself.

We did not measure the other tools. [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5#what-was-measured) publishes its own numbers, taken in another way.

## Limits of PS5 Remote Play MCP

- **Every decision takes seconds**, so it is not for action games.
- **With a real PS5, tested on Windows 11 only.** On macOS and Linux we used a simulated console, and for read-only mode too. A Bluetooth gamepad, half-pressed triggers and a lost Wi-Fi connection are not tested. On a Mac with an Intel processor, `uvx` does not install it in time; use the [separate installation](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#mac-with-an-intel-processor). On Linux you link the console through your browser.
- **`checked_sequence` compares pictures, not meaning.** It needs an area that stands still. On a real PS5 we ran only a short sequence; stopping at a failed step was tested on a simulated console only.
- **Session approval limitations.** Linking with the PIN permits the first session. After that, Claude Code and Codex CLI ask you in the chat, which we tested on a real PS5 once or twice each. Other clients use a command in a terminal, and an agent that can use your terminal could run that command itself.
- **“Sent” does not mean that the game reacted:** the console does not confirm presses.
- **If the background program is killed while a button is held**, the button is not released at once.
- **Lost network packets can leave a button or a stick held.** Ask the agent for `release_all`.
- **A session carries 65,536 stick updates in total**, about 9 minutes of constant movement. Then it drops and reconnects.
- **Taking over during a lost connection:** if you pick up the PS5's own controller then, the restored session may take it away once. Pick it up again. We have not tested this on a real PS5.
- **No sound**, no direct text, and no data about your library, trophies or the store.
- **Unofficial**, not affiliated with Sony. Check PlayStation's terms for your region before use.

## Versions

|  | Code we read | License |
|---|---|---|
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | [781b132](https://github.com/Jeff-Kazzee/ps5-agent-remote/tree/781b1327fe90825f918886f4fdcbed4edef01491), states 0.3.1 | MIT, native part AGPL-3.0 |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | [3cd821c](https://github.com/loykin/psconnector/tree/3cd821c372d84e3acb35417b5d9008361a68568a), 14 commits after release 0.0.2 | MIT |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | [5cb3d8d](https://github.com/GabryXnLab/ludus-ps5/tree/5cb3d8d0369584af77c653be5cb1f242d4f108d6), states 0.1.0 | AGPL-3.0 |
| [homie-ps5](https://github.com/devXpro/homie-ps5) | [30a3da7](https://github.com/devXpro/homie-ps5/tree/30a3da714736cb2469b1142579bc2c64428639fa), states 0.2.0 | AGPL-3.0 |
| [gta-player](https://github.com/FTPAiYT/gta-player) | [c83f765](https://github.com/FTPAiYT/gta-player/tree/c83f765fa09c5613607b3ddec41458eeec2dd62c), states 0.1.0 | Not found |
| [chiaki-hermes-bridge](https://github.com/oups75/chiaki-hermes-bridge) | [72a47f4](https://github.com/oups75/chiaki-hermes-bridge/tree/72a47f4f384440126096157e4103a58657769efd), states 1.0.0 | Not found |
| [ps4-mcp](https://github.com/SirHumza/ps4-mcp) | [5b566f0](https://github.com/SirHumza/ps4-mcp/tree/5b566f0a4dfc901acedeefbe91bcd6a14712467b), states 1.0.0 | Not found |
| [pvz-ps5-agent](https://github.com/Yanamilatte/pvz-ps5-agent) | [0b27223](https://github.com/Yanamilatte/pvz-ps5-agent/tree/0b2722304638e4d4a1920160da1e6b8b0c07bab4), states 0.1.0 | Not found |
