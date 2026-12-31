# The full demo

<!-- full video -->

<picture>
  <source media="(prefers-reduced-motion: reduce) and (max-width: 600px)" srcset="img/demo-narrow-cover.png">
  <source media="(prefers-reduced-motion: reduce)" srcset="img/demo-wide-cover.png">
  <source media="(max-width: 600px)" srcset="img/demo-narrow.gif">
  <img src="img/demo-wide.gif" width="100%" alt="An agent sets up a car in a racing game. It presses right, but traction control stays at 5. It looks closer: the whole panel is selected, not the row. It presses confirm, then right, and the value is 6. After four changes it saves a new setup, in 2 minutes 33 seconds.">
</picture>

Claude Code sets up a car in the menus of Assetto Corsa Competizione, on a real PS5. The pictures above are redrawn from the recording at the end of this page.

## Step by step

**1. The request**, word for word:

> Find ferrari 296 monza setup, apply it for current setup and explain each change

**2. It looks first.** The agent takes a screenshot and finds the setup menu. The web page with the setup turns out to be behind a bot check, so it says so and takes the values from a file in the project folder.

**3. A press does nothing.** It wants to raise traction control (TC) from 5 to 6 and presses right.

| What the agent wrote | What it did |
|---|---|
| "TC still reads 5; only the background changed." | took a screenshot in full resolution |
| "The whole panel is selected but no single row is focused." | pressed confirm to step into the panel |
| "The TC row is now highlighted." | pressed right again |
| "TC is 6 ✓." | went on to the next value |

**4. Four changes, a new name.** It saves the setup as a new one, so that nothing is overwritten.

| Setting | Before | After |
|---|---|---|
| Traction control | 5 | 6 |
| Rear anti-roll bar | 2 | 1 |
| Front anti-roll bar | 4 | 5 |
| Rear wing | 12 | 10 |

This took 2 minutes 33 seconds, with the web search and the explanations.

**5. The second request:**

> I'm struggling in the slow corners: the rear steps out on exit.

| Setting | Before | After | Why, in short |
|---|---|---|---|
| Traction control | 6 | 7 | more traction on the exit |
| Rear anti-roll bar | 1 | 0 | a softer rear has more grip on exit |
| Rear toe, both wheels | 0.12° | 0.14° | a calmer rear, for a little top speed |

It types a new name on the on-screen keyboard and saves again. This took 1 minute 55 seconds.

## What is real

- **The console, the game and the agent.** Recorded on November 6, 2026 on a real PS5, with Claude Code 2.1.318 and Claude Opus 5.5.
- **Every value, quote and time on this page.** They are read from the recording.

## What we prepared

- **A file with notes** in the project folder: a reference setup for this car and track, and tuning rules such as "one or two clicks per value" and "save under a new name". Without it, the agent would depend on what it finds on the web.
- **The menu was already open**, and the console was already linked.
- **The animation is drawn.** The screen is simplified, the first request is shortened, and the waiting is cut.

## What it does not show

- **Version 0.3.0.** The recording was made with an earlier version. [What has been tested](../README.md#what-has-been-tested) lists which parts of 0.3.0 were tried on a real PS5, which only on a simulated console, and which not at all.
- **A faster lap.** The recording ends in the menu. Nobody measured whether the setup is better.
- **How often it works.** This is one session, not a success rate.

## The original recording

<details>
<summary><b>Show it: 9.3 MB, 28 seconds, sped up 10 times</b></summary>

<br>

Left: the chat with Claude Code. Right: the PS5 screen the agent is looking at.

![The original recording: Claude Code changes a car setup in Assetto Corsa Competizione on a PS5](demo/acc-car-setup.gif)

</details>

## Try it

Follow the [Quick start](../README.md#quick-start), open a menu that you know well, and ask: *What is on my PS5 screen?*
