# Changelog

## [1.14.0] - 2026-11-28

### Fixed
- **Lumo no longer checks files or adds things without end.** Since 1.13.0 the model decides about reading files, and a weak model could then list, read and verify round and round, or write file after file, until the 60-step limit (a whole day of free requests). `lumo/governor.py` counts the loops, and nothing in it is a keyword list. A step that only looks (reading, listing, searching, web, a shell `cat` or `ls`, a plan update) adds to a count that any real work resets (a file written, something run, the first check after edits). After 7 steps of only looking the model gets one plain nudge (5 in a plain question); after 12 further reads are refused with the reason; after 16 the run ends with a message that says why and how to go on. The same read twice is noted, the third is refused until something changes; a check that already ran with nothing changed in between is refused; a plan of more than 14 steps gets a note and more than 24 is refused. Edits and files with nothing run get a nudge at 10 and 20 and end the run at 30 (or 40 new files). Planning and the helper workers are left alone; `governor: false` in the settings switches it off.

### Added
- **A checkpoint for every task.** After a task that changed files, `history/checkpoints/<id>/` keeps the original text of every file it overwrote, what it created, deleted and moved. `/checkpoints` lists them (newest first, 12 kept), `/rollback [n]` puts a whole task back after one confirmation, and a rollback is a checkpoint too, so it can be undone. They survive a restart. At the end of a task Lumo also runs a regression check without the model: functions and classes that existed when the task began and are gone now, and the last passing test command (`unittest`, `pytest`, `--selftest`, `npm test`, `cargo test`, `go test` ...) run once more when files changed after it. Only when something is wrong does the model get one extra request to restore it.
- **A code map.** `lumo/codemap.py` lists every code file (Python, JavaScript, TypeScript, HTML scripts, Lua) with its functions, classes, methods and line ranges, built without the model and refreshed file by file. The new `code_map` tool answers "where is it" (an overview, the outline of one file, or `find` by words) so the model reads only the right range with `read_file(start_line, end_line)`. A repair now starts with a pointer taken from the traceback: "game.py line 9 is inside method Player.update (lines 8-9)". A file with a syntax error still gets its outline. `/map [name]` shows it to you.
- **A stronger model after the same error twice.** `lumo/escalate.py` compares failures of `run_shell`, `run_python`, `verify_files` and `render_video` by signature (numbers, paths and timings ignored). The second identical failure sends the next 3 requests to the best-ranked coding model that is clearly better than the current one and not resting, then back to the model you chose. Once per message; nothing happens when no stronger model exists. `/escalate on|off`.

### Changed
- The system prompt and tool rules teach "find before you read" (`code_map`, then a line range) and "do not keep looking, do not keep adding".

## [1.13.0] - 2026-11-26

### Fixed
- **`/cd` is remembered.** The folder chosen with `/cd` was only kept in memory, so the next start opened `~/workspace` again. It is now saved in the settings (`workspace`), and a start from your home folder or the Lumo folder opens the workspace you used last (`~/workspace` only when none was saved). Order: a folder on the command line, then the folder you started in, then the saved workspace, then `~/workspace`. A saved folder that no longer exists falls back with one plain line. `/cd -` returns to the previous folder, `/cd` shows the current one, quoted paths work, and the folder you leave gets its conversation saved first. Tested with real restarts of the program.
- **"SKIPPED: not needed" when you asked to fix something.** The scope guard answered every reading tool with `SKIPPED: not needed` unless the message held a file name or one of a few keywords. "benerin", "betulin", "kok error?" and "coba lagi" were not on the list (and a question mark made them Q&A without a fix), so the broken file was never opened and the model reported it as skipped. Now the **model decides** whether a request needs your files: the reading tools always work, and the system prompt says when to look (existing work, a named file, something to fix, change, continue, check or explain, an open error) and when not to (greetings, questions, research, calculations, writing, a brand-new build). Only the long history files keep a limit (150 lines, twice per task), and greetings still get a plain answer without tools.

### Added
- **Fix requests are work, with a routine.** `lumo/fixmode.py` recognises fix and error messages in Indonesian and English ("benerin", "betulin", "perbaikin", "kok error?", "ga jalan", a pasted traceback) and sorts them as tasks, not questions. The last error that is still open is remembered between messages, so a bare "benerin" or "coba lagi" knows what to repair. The system prompt then carries a short FIX MODE: reproduce, open the file the error names, find the real cause (look the name up, never guess), one edit that fixes every occurrence, run again, report. Never skip the failing file, never delete the feature.
- **No feature is deleted to dodge an error.** After a write or an edit of an existing code file (Python, JavaScript, TypeScript, HTML, Lua) the result lists the functions and classes that are gone and tells the model to put them back and fix the cause; a big cut without lost functions is noticed too, and the user sees a `removed: ...` line. The system prompt, the tool rules, the loop guard, the debug skill and the video skill all say the same: an error points at one wrong name, value or call, not at the feature; after four distinct attempts the feature stays in place and the user is asked.
- **A stricter verifier.** Code that looks cut off or left for later (`# ... existing code ...`, "rest of the code here", "your code here") is an error; warnings for a bare `except:`, `except Exception: pass`, a mutable default argument, a function with no body, unused imports, an empty JavaScript `catch`, `eval`, and a hard-coded secret.
- **Six more video templates (37 templates in total):** `video-promo`, `video-data-chart`, `video-tutorial`, `video-slideshow`, `video-science` (bubble sort, orbits, waves) and `video-countdown` (ring, ticks, fireworks). Each has a self test and was rendered to a real MP4 with sound; all have a vertical option.

- **README media.** A hero GIF, a recording of a real Lumo session in the terminal, and six videos rendered by Lumo's own video engine from the new templates (promo, tutorial, data story, science, countdown, kinetic text), each with a silent GIF preview and an MP4 with sound. Sources and a GIF helper are in `assets/media/`. The clips led to two small template changes: the promo button widens for a long call to action, and the backdrops of the promo, data-chart, tutorial and kinetic-text templates drift slowly so the render check no longer reports frozen frames.

### Changed
- **`design-skill` rewritten (12 KB to 35 KB).** A brief and a design plan before any code, a direction table, tokens with a dark set, ten palettes whose contrast is checked by a runnable test, type scale and safe stacks, layout and spacing rules, every component with all its states (buttons, fields, dialogs, toasts, tables, empty and loading states), motion, WCAG 2.2 checks, and special parts for game HUDs and touch controls, dashboards and charts, landing pages and shops, terminal output and mobile screens; copy rules, the generic-AI patterns to avoid, a review loop with concrete checks, good and bad examples.
- **`video-skill` starts from the genre, not from a fight (25 KB to 37 KB).** A table maps what the user asks for to a genre and a template (17 genres), then a playbook for each: structure with seconds, building blocks, sound, mistakes. Fights moved behind the other genres. New runnable examples (data story, square countdown with fireworks, beat visual), and a table of repairs: fix the call, never remove the feature.
- **`code-quality-skill` (12 KB to 18 KB).** A blueprint before code, rules for shape and naming with a before and after, checks per kind of project (CLI, browser game, web, server, bot, data script, Termux), a runnable table of test cases, and what to do with each verifier message. `debug-skill` gets a routine for "fix it" messages.
- The system prompt's "Writing code" section is stronger (checkable requirement lines, shape, errors, prove it, read the finished file once).

## [1.12.4] - 2026-11-20

### Fixed
- **Installing was blocked while the user had asked for it.** The 1.11.2 guard let package managers run only when the message contained an exact install word ("installin" did not count) or an error said "is not installed" ("ffmpeg not installed yet" did not), so a video task that needed ffmpeg and Pillow was refused twelve times, the model asked the user for permission twice and finally told the user to run `pkg install` by hand. Now package managers run **while Lumo is working on a task** (a request to build, fix, run or do something) and are refused only when nothing is being worked on: a greeting or a plain question. System-wide upgrades and removals (`upgrade`, `full-upgrade`, `uninstall`, `autoremove` ...) still need the user to ask. The system prompt tells the model to install a missing tool itself right away (Termux `pkg install -y`, Pillow is `python-pillow`, Debian `apt-get install -y`, pip with `--break-system-packages` when needed) and not to ask or to send the user to the terminal.
- **"this identical call has already failed 3 times" fired after the script had been edited.** The loop guard now counts the changes made to the workspace in the turn (an edit, an install, a successful command): the same `render_video` call after a change is a new call.
- **Every bad sound is reported at once (lumovideo 1.3.2).** A wrong `v.sfx` name or option used to stop the script at the first one, 15 seconds per try (`hiss`, then `buzz`, then `zap(dur=...)`). Bad calls are now collected and `render()` lists all of them in one error, with the options of the function for a wrong keyword and the list of valid names once.

### Changed
- **Better code, in every mode.** A "Writing code" section in the system prompt (settle inputs, outputs and edge cases first, complete files without placeholders, look names up instead of guessing, run it, fix the root cause, fix every occurrence of the same mistake in one edit) and the `code-quality-skill` loads for code work in any mode, not only in multi-agent mode.

## [1.12.3] - 2026-11-20

### Fixed
- **The logo vanished when Termux was zoomed and never came back.** The logo rows held only ordinary spaces with a background colour. When the screen is resized (a zoom changes the number of columns) Termux treats such a row as empty and throws its colours away. The coloured cells now hold a no-break space, which keeps the row alive through a zoom; `/banner` prints it again at any time.

### Changed
- **The logo has more body.** Letters shaded from light at the top to deeper at the bottom, a darker shadow one pixel down and to the right, and a thin gradient line under the word. Still no tagline, no table and no decoration around it.

## [1.12.2] - 2026-11-17

### Fixed
- **"lanjutkan kerja mu!" no longer digs through the transcript.** In a fresh session the last conversation (messages, plan, todo list, handoff) is now loaded first when the message is a continuation ("lanjut", "lanjutkan", "continue" ...); before, the model had no context and read `history/transcript.md` six times in a row. With nothing saved it says `Nothing to continue in this folder.` without sending a request. Reading `history/transcript.md` or `history/archive/` is capped at 150 lines at a time and two reads per task (search them instead).
- **"ya", "ok", "oke", "sip", "siap" are answers again.** Since 1.11.2 they counted as greetings and got a no-tools reply, so confirming a question of the AI did nothing. Only real pings ("woii", "halo", "p", "?", laughs) are answered without tools.
- **The logo no longer comes out striped.** Block glyphs leave thin seams on some phone fonts. The LUMO letters are now drawn with background-coloured spaces, which the terminal fills itself (no seams), in plain blocks without colour. The tagline, the `C O D E` letters, the beam and the animation are gone: the logo and one line with the name, version and `/help`. `/banner bold|mini`.

### Changed
- No mode announcements: `◇ Q&A mode` and `◇ build mode` are not printed any more; the skills line has no symbol.
- The outside-workspace question is three short lines (`Outside the workspace`, the action, the folder) instead of a red WARNING box with a paragraph. System areas still say so and need a typed `yes`.

## [1.12.1] - 2026-11-17

### Changed
- **A quiet startup.** The boxed table under the banner (workspace, provider, model, fallback, access, memory) is gone: the prompt line already shows workspace, model, access and requests, and `/status` has the rest in plain rows. After the logo only things that need saying are printed: a warning when the random router is the model, a line when multi-agent is on, a line when a request saver is active. The prompt line says `multi` instead of a symbol when multi-agent is on.
- **Plainer wording everywhere I had added text.** The resume question is `Resume it? [y/N]`; the other startup notes are one short sentence each. The multi-agent messages state facts (smart, worker, link, limits) without descriptive taglines or decorative symbols.
- **The model is told how to write.** The system prompt now asks for plain words and short sentences, no exclamation marks, no emojis, no stock openers or closers ("Great question", "Certainly", "Tentu!", "Dengan senang hati", "Berikut adalah", "Semoga membantu"), no recap of the request, no announcing what it is about to do, and natural everyday Indonesian instead of stiff or slangy wording. A greeting gets one short, plain sentence.

## [1.12.0] - 2026-11-17

### Added
- **`/multiagent test`**: a real check of the whole multi-agent machinery against your real provider, about 4 requests. (A) does OpenRouter accept the `openrouter:subagent` server tool for your smart model (status, worker model, the answer, usage fields), (B) can the light model read real files through the local worker, (C) can it condense an error. Prints PASS/FAIL lines with the reason and saves them in `history/multiagent-test.txt`, so a failure can be copied and sent.
- **A request budget for the worker.** Every worker request counts toward the daily limit of a free model, so: at most 3 worker jobs and 8 worker requests per task (`/multiagent budget jobs|reqs|digest|low <n>`, `/multiagent budget reset`), at most 6 model turns per job (the worker is told to batch its tools), identical `extract` jobs are answered from a session cache until a file changes (tests are never cached), and the end-of-task line shows `N req (worker M)`. `/multiagent status` shows the budget, this task's use and the free requests left today.
- **Automatic pause.** When a free smart model has 10 or fewer requests left today, the worker stops by itself: `delegate` disappears from the tool list, the server tool and the multi-agent prompt are left out, you are told once, and everything resumes when the limit resets (00:00 UTC).

### Changed
- **Error digests are rarer.** Only failures with at least 3500 characters and 30 lines are condensed by the light model (before: 1800 characters), the same error is condensed once, at most 2 per task.
- **Big battles render much faster (lumovideo 1.3.1).** A sound is now synthesised once per variant instead of once per shot: an 86-actor, 360-shot battle compiled in 54 s and now takes about 5 s, with identical sound.

## [1.11.2] - 2026-11-16

### Fixed
- **A greeting no longer goes back to old work.** A ping or greeting ("woii", "halo", "p", "?", "wkwk", "kamu siapa?") is answered in one or two friendly sentences with no tools at all. Before, the restored conversation made the model carry on with the old task and it ran `pkg search pillow pyarrow protobuf pydeck altair`.
- **Nothing is installed unless asked.** Package managers (`pkg`, `apt`, `pip`, `python -m pip`, `npm`, `yarn`, `pnpm`, `cargo`, `gem` ... for install, search, update, upgrade, remove) are skipped with an explanation unless the message asks for it ("install", "pasang", "pip", "dependencies" ...) or a program that the user asked for stopped on a missing module in this very turn. A greeting never installs anything.
- **"Unfinished work found in history" no longer resumes by default.** The question is now `Enter = no, a new start · y = yes`; work older than 24 hours is not even offered (`/resume` still goes back to it), and a finished conversation is only continued automatically within 3 hours of the last message (`auto_resume_hours`, `resume_ask_hours` in the config).

### Changed
- **A clear, crisp logo.** The ring emblem was too low-resolution and looked blurry on a phone. The default banner is now a big bold `LUMO` in solid rounded letters (half blocks, hard edges, aurora gradient), a beam of light with a gold spark, `C O D E` with the tagline, and the version. Styles: `/banner bold` (default), `thin` (thin double-line letters), `emblem` (the ring), `shadow` (shadow letters, 41+ columns), `mini` (one line).

## [1.11.1] - 2026-11-15

### Changed
- **A new banner, not just new colors.** The startup screen is now an emblem (a glowing ring with a four-point star and a small gold satellite, painted two pixels per text cell) next to a letter-spaced `L U M O  C O D E` title, a gradient rule, the tagline and the version, followed by a session card with a rounded frame whose color flows from cyan to rose. It adapts to the screen: a 16 px emblem beside the title from 42 columns, 12 px from 38, 10 px from 36, and the emblem above the title below that, so a phone in portrait gets the new look too (the old chunky logo only showed up on narrow screens before). Termux is recognised as a 24-bit color terminal even when `COLORTERM` is not set (`LUMO_COLOR=256` forces 256 colors). The lines appear one after the other when the terminal is interactive (`/banner anim off`).
- `/banner [aurora|shadow|mini]` shows the banner again and remembers the style (`shadow` is the big shadow-lettered LUMO for 41+ columns, `mini` is one line).
- Multi-agent mode keeps the coder strong: when it is switched on (or at the first request) a smart model that is the random router, or weaker than the worker, is replaced by the best coding model available (`/multiagent smart [id|n|auto]` chooses by hand; a model you picked yourself is never replaced unless the worker outranks it). The system prompt gets a "Code quality" standard (design the edge cases first, complete files without placeholders, verify and run, delegate big test runs, fix the root cause, re-read before finishing; the worker never writes code) and the `code-quality-skill` is loaded for build and task requests.

## [1.11.0] - 2026-11-15

### Added
- **Multi-agent mode** (`/multiagent`, or `--multiagent` at start). A smart model (the one chosen with `/model`) plans, writes code, answers and repairs errors; a light worker model unpacks and reads files, runs tests and condenses errors. Two links connect them: the OpenRouter server tool `openrouter:subagent` (one entry in the request's `tools` array, the worker model in `parameters`) and a local `delegate` tool (`role=extract` or `role=test`) that works on your workspace with a small read-only toolset. `/multiagent worker [id|n|auto]` picks the worker (automatic: a lighter model of the same provider), `/multiagent server on|off` switches the server tool. When OpenRouter refuses the server tool, Lumo drops it for the session and carries on with `delegate`. A failing check with long output is read by the light model first (digest plus raw tail).
- **Scope guard.** Questions, small talk, research and new builds no longer start by listing folders or reading files: reading tools answer "not needed" unless the message points at the workspace (a file, folder, path, `@file`, "fix", "continue" ...). The planning prompt no longer scans the workspace on its own.
- **New banner.** Shadow-lettered LUMO with an aurora gradient and a glint, a rounded session card, and a multi-agent row; three logo sizes for narrow phones.

- **Videos you can follow (lumovideo 1.3).** The automatic `Show` camera frames the action (heroes outrank a crowd; groups are closed in on; look-ahead smoothing), `Show.focus(...)` and `Show.camera_auto(...)` direct it, figures have a rim light, and the render report warns when shots, hits or explosions happen outside the picture or no character is in view. The soldiers-and-zombies template no longer starts the horde 1400 px away (shots at invisible targets) and no longer pins a fixed camera; the story template uses the automatic camera. `video-skill` adds "stay on the request and make it connect" and a five-line storyboard.

### Changed
- The system prompt describes a modest, general AI agent (not a coding project machine): plain tone, honest about what it does not know, no bragging, files stay untouched unless the request is about them.
- Small talk ("hi", "thanks", "who are you") is answered in Q&A mode.
- The earlier-conversations note says plainly that it is background and must not be opened unprompted.

## [1.10.0] - 2026-11-12

### Added
- **Any kind of video.** The video skill now says plainly that every video can be built (stories, characters, battles, explainers, promos, tutorials, slideshows, data stories, trailers, 3D scenes) and that templates are only starting points. New templates: `video-soldier-zombies`, `video-3d-fight`, `video-3d-scene`, `video-story`.
- **Your own moves.** `define_pose(name, base, **angles)` and `define_move(name, keys, hit=...)` invent poses, animations and attacks that work in `Fight`, `Actor.play` and `Figure3D.play`; validation explains every mistake. Twenty built-in attacks (new: palm strike, side kick, low kick, headbutt, shoulder charge, dropkick, hammer fist, flying knee) and ten gestures and actions (shoot, reload, throw, wave, cheer, point, salute, surrender, zombie bite), more than seventy poses, eight gaits (zombie, march, sneak, limp, rifle, sprint ...).
- **Actor and Show.** Stickmen for any 2D scene: walk in any gait, play any move or pose, speak in captions, carry and fire rifles and pistols (tracers, muzzle flash, shells, hit sparks, hit points, falling), zombies, explosions, camera path, sound.
- **Real 3D.** `Scene3D` (perspective camera, flat lighting, fog, shadows, depth sorting, boxes, spheres, cylinders, cones, labels, glows), `Figure3D` (a 3D stick figure that uses the same poses, moves and gaits, yours included) and `Scene3D.from_fight(fight)`, which shows a 2D fight's choreography in 3D with a moving camera.
- **No more guessing.** `video_api` tool and `python lumovideo.py --api [topic]` print the real names from the live library, with complete example scripts; every unknown name or attribute raises an error with the closest real names and the full list; a failed render points the model to `video_api`.
- **Memory across restarts.** Lumo restores the last conversation of a workspace when it starts (also after it finished normally, not only after an error), keeps a never-compacted index of every request (`history/requests.md`) that is part of every prompt, and tells the model where to search the older chat. `/remember on|off` switches it; `/clear` starts a new topic.

### Fixed
- A render that failed half-way left ffmpeg running; it is stopped now.

## [1.9.0] - 2026-11-10

### Added
- **Smoother video.** `standard` quality now renders at 60 fps (draft 24); scripts that ask for 30 fps or less get motion blur automatically (`Video(..., blur=N)` or `LUMO_VIDEO_BLUR` to choose); frames are drawn on up to four CPU cores at once (`LUMO_VIDEO_WORKERS=1` disables it; a script with hidden state between frames is detected and drawn on one core). A parallel render is byte-identical to a single-core one.
- **Better fights.** Every pose change is blended from the pose the body really had (no more snapping between moves), twelve attacks (new: hook, elbow, knee, axe kick, superman punch), backflip dodge (`dodge(..., style="flip")`), knock-back on hard hits, hit flash, dust, a fading streak behind the striking hand or foot, camera punch-in on hard hits, footwork (`step`), and a new director: flurries, trades of blows, blocks, dodges, counters, taunts and jumps, fitted to the requested length (`auto(pace=...)`). Stages now have drifting dust, fireflies, embers and camera flashes.
- **Over 80 synthesised sound effects** in eleven families (new: weapons and creatures, for example `gunshot`, `reload`, `groan`, `zombie_death`) (every call sounds different; `sfx.names()`, `v.sfx("punch", 1.5)`), footsteps per surface, optional voices (`Fight(voices=True)`), a reverb, filters and echo toolbox, and a faster mixer.
- **Real sounds from the internet.** New `find_sound` tool and `sfx.net()` / `find_sounds()` / `fetch_sound()` / `load_sound()` / `sfx.file()` in lumovideo: free CC0 and CC-BY recordings from Openverse (Freesound too with a `FREESOUND_API_KEY` secret), https only, private addresses refused, cached in `sounds/` with `CREDITS.txt`, synthesised fallback when offline. `Fight.use_sounds(...)` and `Fight.use_internet_sounds()` use them for hits and steps.
- **How to play.** New `/play [video] [--gallery]` command; the render result and the script's own output now list the exact commands (`termux-open`, copy to the Gallery with `termux-setup-storage`).
- **Daily free-model limit.** The OpenRouter limit message now says whose limit it is (the account's, not Lumo's, and shared by every `:free` model), when it resets in the phone's own clock, and the ways out; when `/rotate` is on and another provider already has a saved key and a chosen model, Lumo continues there automatically instead of stopping.

### Changed
- `video-skill` rewritten around smooth output, varied sound, how to play and using as few requests as possible (templates first). The no-download rule now allows free sound effects with credits, never music, lyrics or footage.

## [1.8.0] - 2026-11-09

### Added
- **2D video with Python.** New `render_video` tool: runs an animation script written with the bundled `lumovideo` library and produces a playable MP4 (H.264 + AAC, faststart) inside the workspace, then probes it and returns checks (blank frames, motion, brightness, sound). `video_info` inspects any video. Both ask permission like `run_python`, stay inside the workspace, and are offered in the strictest limit saver only when the request mentions video.
- `videokit/lumovideo.py`: one file, Pillow + ffmpeg only. Canvas with camera, shake and parallax, easing and keyframes, scenes with ten transitions, synthesised sound effects and music, a stickman rig (30 poses, 20 moves, weapons), a fight director (`Fight.auto` or scripted: blocks, dodges, hit stop, slow-motion K.O., health bars, stages), typewriter, particles, bar chart, subtitles, automatic frame checks, a GIF fallback without ffmpeg and `--check` / `--selftest`.
- New `video-skill` (workflow, defaults, library reference, fight choreography, other video kinds, craft rules, troubleshooting, examples executed by the tests) and three templates: `video-stickman-fight`, `video-explainer`, `video-kinetic-text`.
- Eight new game templates on the engine kit: `game-pong`, `game-shooter`, `game-asteroids`, `game-tetris`, `game-memory`, `game-racing`, `game-platformer`, `game-tower-defense`.
- The prompt tells the model to make a video only when asked and never to add extra videos, GIFs, music or files.

### Changed
- The engine kit is now version 2: on-screen buttons built from `CONFIG.controls` (`dpad`, `lr`, `lr-action`, `action`, `stick`, `none` or custom buttons), a touch stick, edge-triggered keys (`pressed`), particles, floating text, screen shake, flash, named sound effects, saved mute setting, `swipe()`, helper maths, a live region for screen readers, focus on the overlay button and protection against a key press and a click both starting the game twice. A frame error no longer stops the loop.
- `game-snake`, `game-breakout`, `game-runner` and `game-flappy` were rebuilt on it: timed bonus food, power-ups and level patterns, duck and flying obstacles with coins and parallax, pipes with caps and moving pipes.
- The template list in the system prompt is shorter (default file and the usual variables are stated once), which saves tokens on every request even with 27 templates.

## [1.7.0] - 2026-11-07

### Added
- Four new game templates built on one shared engine kit (canvas scaling, clamped time step, keyboard, pointer and on-screen buttons, HUD, start, pause and game-over screens, guarded best score, optional sound): `game-snake`, `game-breakout`, `game-runner` and `game-flappy`.
- The Node harness now plays every template that uses the kit (presses keys, drags, plays until game over, restarts, pauses) and fails on errors or NaN values, and the page check runs for every shipped HTML template instead of a fixed list.

## [1.6.0] - 2026-11-07

### Added
- A second hidden limit saver for the strictest case. It is not listed in `/help`, in Tab completion or in this README. The existing one keeps its name and its balanced behavior (level 1). The new one is the maximum level (level 2): everything level 1 does, with smaller limits, and it also shortens the skill and template lists in the prompt, cuts notes and project text to under half, shortens tool descriptions, leaves out rarely used tools unless the request mentions what they do, archives old history by itself the way `/compact` does (no model request), plans without web research, and asks the model for short answers and as few tool calls as possible. On a typical build request each request is about 30 percent smaller before any history (measured: 16.4k to 11.2k estimated tokens). Error fixing, automatic verification, the template check and the safety rules stay on at every level.
- The saved choice is `false`, `true` (level 1) or `2` (level 2) in `config.json`; older configs keep working.

## [1.5.0] - 2026-11-07

### Added
- `/compact` now archives the older part of the conversation. Everything except the newest 15 messages is written to `history/archive/compact-<time>.md` and removed from the history that is sent to the model, so every later request is smaller and the key reaches its limit later. Nothing is deleted: the archive holds the full text and `history/transcript.md` keeps the session log. No model request is used, so it works when the key is rate-limited, and if the archive cannot be written nothing is removed. A short note takes the place of the archived messages: it names the archive and repeats the first request, the last request before the cut and the current task.
- `/compact summary` keeps the earlier behavior, where the model writes a summary of the earlier conversation. Automatic compaction is unchanged.

## [1.4.0] - 2026-11-06

### Changed
- The project is now called Lumo Code (it was Axion Code). The Python package is `lumo`, settings live in `~/.lumo`, the project file is `LUMO.md` and the environment variables start with `LUMO_`. Existing installs keep working: `AXION_*` / `AXON_*` variables, `~/.axion` (copied once into `~/.lumo`, the old folder stays) and `AXION.md` are still read.
- Startup shows a new LUMO wordmark with a color gradient (two sizes for narrow phone screens, plain ASCII fallback, no color when `NO_COLOR` is set). `assets/lumo-banner.svg` is the same logo for the README.
- The six imported skills keep their text; only the assistant's name changed from Axion AI to Lumo AI, and their checksums in the tests were updated.
- Example projects in the guides and the README no longer use the playful bunny theme.

### Added
- All 25 built-in guides were extended. Each now opens with "Quick rules (read first)" and a safety note written for that topic, and ends with good and bad examples, common mistakes with fixes, and a checklist. The runnable examples are executed by the test suite.
- A new guide, `safety-skill`, with refusal and jailbreak examples (good and bad answers), prompt-injection handling and a decision test for doubtful requests.
- Safety layers: `prompts/safety-rules.md` is part of every prompt (refusals, jailbreak tricks, prompt injection, secrets), `skills/safety-skill.md` explains how to apply it with good and bad examples, and `lumo/guard.py` refuses blatant requests for malware, fraud tools or weapons before any model request is spent. Defensive and educational wording passes.
- A hidden limit saver for rate-limited keys. It is not listed in `/help`, in Tab completion or in this README.

## [1.3.0] - 2026-11-05

### Added
- More AI providers: Anthropic (native Messages API), xAI (Grok), OpenAI, Google Gemini, Groq, Mistral, DeepSeek, Together, Cerebras, Fireworks, NVIDIA NIM, Ollama, LM Studio and any OpenAI-compatible URL. Each provider has its own key and remembered model. `/provider`, `/key [provider]` and `--provider` manage them.
- `/checklimit` shows the remaining allowance: credits, free daily quota and rate limit for OpenRouter, and rate-limit headers for the other providers. `/checklimit probe` reads them with one small request.
- The model list is refreshed in the background every 12 hours and sorted by estimated capability. Offline, the last list is kept.
- Plans carry acceptance criteria, risks, assumptions, out-of-scope items and a check for every step. A plan check reports features that no step mentions.
- `NOTICE` file.

### Changed
- The AI chooses skills itself with `use_skill` (several names at once). `/skill mode auto` restores automatic selection.
- The license is now Apache-2.0 (was MIT): explicit patent grant, notice preservation and no trademark grant. Copies released earlier under MIT stay under MIT.
- Question-and-answer mode and the planning prompt were rewritten; `PLAN_MAX_STEPS` is 12.
- Models that reject `max_tokens` or `temperature` (newer OpenAI models) are detected once and remembered.
- Fallback models are on by default only for OpenRouter's free models; paid providers switch only when `/rotate` is on.

## [1.2.0] - 2026-11-01

### Added
- `reasoning-skill` for hard questions: restate, choose a method, compute and cross-check instead of guessing, and answer in a short fixed shape. Runnable examples cover exact arithmetic, enumeration and seeded simulation.
- `algorithms-skill`: constraints to complexity target to pattern, brute force first, a stress-test helper that shrinks failing inputs, and reference code for binary search on the answer, sliding window, prefix sums, Dijkstra, BFS, union-find, topological sort, dynamic programming, intervals and backtracking. `tests/test_skill_algorithms.py` cross-checks every function against brute force.
- `scripts/page_check.js` loads an HTML page in a stub browser at portrait and landscape sizes and reports exceptions, canvas size and draw calls per frame, so a blank or frozen screen is found before the user sees it.
- Question-and-answer mode can use `run_python` for calculations and brute-force checks. It asks for approval as usual and is told never to change files.

### Changed
- Skills, templates and prompts no longer demand extra features. The "at least two mechanics beyond the template" lists, the "minimum bar" in `game-skill` and the planning rule for features beyond a template are replaced by rules that follow the request: adapt the template to what the user described and add nothing they did not ask for.
- `code-quality-skill` opens with a work order (read first, list requirements, pick examples, smallest design, small steps, review the diff) and checks every requirement against evidence.
- `debug-skill` covers empty canvases, bugs that appear only in landscape, smeared text, wrong results without errors and regressions.
- `game-skill` has a first-frame checklist. `design-skill` keeps small edits small and keeps text crisp.

## [1.1.1] - 2026-11-01

### Fixed
- The agent no longer works on files outside the current request. The automatic UI review used to fall back to every HTML page in the workspace when the request had changed none, so an unrelated request could end with edits to an old page. Automatic checks now look only at files the request created or changed, and the UI review runs for build requests only.
- The plan, todo list and automatic instructions of earlier work no longer carry over to a new request, and skills picked for earlier work are not reused. `continue`, `lanjut` and `/resume` still resume unfinished work, and `/resume` no longer starts a new plan.
- The type of files in the workspace no longer selects a skill on its own.
- The verification header is not printed when only notes or data files changed.

### Changed
- The prompts state the current request and a scope rule: leave other files alone, create only the files the task needs, keep new files inside the workspace, and report unrelated problems instead of fixing them.
- Saved notes are marked as reference material that may belong to earlier work.

### Added
- `tests/test_scope.py`: regression tests, including a session against a fake server that reproduces the reported behavior.

## [1.1.0] - 2026-10-30

### Added
- Multi-provider web search with automatic fallback, caching and rank fusion (`web_search`), kinds for news, code, Q&A, docs, packages, papers, wiki and discussion, and optional Brave, Tavily, Serper and SearXNG backends.
- `deep_research`: several queries in parallel, pages read in parallel, matching passages returned with dates and source URLs.
- `package_info`: latest version, release date, requirements and install command from PyPI, npm and crates.io.
- `web_fetch` accepts several URLs and reads them in parallel; independent web lookups in one model response run in parallel.
- Lessons that persist between sessions (`learn`, `recall`, `/lessons`) and agent-written skills (`create_skill`, always approved by the user). After a turn that fixed an error the agent is asked once whether anything is worth keeping.
- Commands `/search`, `/dig` and `/lessons`.
- Twelve skills with runnable examples: research, testing, security, database, git, javascript, command-line tools, scraping, bots, performance, documentation, self-improvement.
- Eight templates: game-puzzle, dashboard, docs-site, api-python, api-node, cli-python, bot-telegram, scraper-python.
- Tests for search providers, lessons, learned skills, skill examples and code templates.

### Changed
- Prompts: neutral wording, an explicit research protocol, a debugging protocol and a learning step; the agent no longer adds self-promotion to what it generates.
- The startup banner is a plain header; `/abilities` is now `What Lumo Code can do`.
- Limit per user message raised from 40 to 60 steps.
- Template variables are escaped for string literals in code templates.
- External skills can declare `keywords:` in their front matter for routing.

### Fixed
- Compressed responses are decompressed with an output limit (a small download could expand without bound).
- Page text is decoded with the charset from the `<meta>` tag when the HTTP header has none.
- Timeouts and HTTP 429/5xx responses are retried once for GET requests.
- A search engine answering with an HTTP error was treated as "no results".
- Leftover non-English labels in the website audit output.
- The OpenRouter referer pointed to a repository name that does not exist.

## [1.0.0]

First public version.
