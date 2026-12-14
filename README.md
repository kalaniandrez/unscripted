# Unscripted

**A teleprompter for talking points, not scripts.** You talk in your own words. Each point lights up when you get to it and checks off with the time you said it. Speech-to-text runs on your Mac (Whisper on Apple Silicon), so nothing leaves your machine.

![Unscripted: points check off as you talk, with a live transcript beside them](docs/demo.gif)

<sub>A real run: the local listener transcribing a spoken test file while the points check off in order.</sub>

## Why

Reading a script on camera sounds like reading. A sticky note of bullet points gets half of them skipped. Unscripted sits in between: you write the points, it listens, and it shows which one you are on, which ones you covered, and what is left.

## What it does

- **Points that check themselves off.** Each point has a few keywords, including the ways a transcriber mishears them. Say enough of them and the point lights up; move on and it gets a check and a timestamp.
- **A live transcript** beside your points, with times, so you can look back mid-take.
- **Focus view and a floating strip** (`F`, `T`): the current point in big type, or a small always-on-top strip to park right under your camera.
- **A Mac app with your webcam and Record.** See yourself beside your points. Record writes a 1080p `.mov` plus a JSON of every sentence and every point in video time, ready for editing.
- **Local and private.** The listener serves only on `127.0.0.1`, answers only its own page, calls no cloud service, and turns itself off after 20 idle minutes.

## Quick start

You need an Apple Silicon Mac (the listener runs Whisper on MLX) and Python 3 (tested with 3.14).

```bash
git clone https://github.com/kalaniandrez/unscripted.git
cd unscripted
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./start.sh
```

`start.sh` starts the listener and opens `http://127.0.0.1:4492/?talk=example`. Press **Listen** (or Space) and talk through the example. The first run downloads the Whisper model from Hugging Face (about 1.5 GB); after that it loads in seconds. The first time, macOS asks whether Terminal may use the microphone.

Another language: `./start.sh example es` (any Whisper language code).

No Apple Silicon? Safari and Chrome can use their own speech recognition instead: run `python3 -m http.server 8000` in the folder and open `http://localhost:8000/?engine=browser`. Those speech services may send your audio to Apple or Google, which is why this mode is opt-in.

![Focus view: the current point in big type, the next one, and your last words](docs/focus.png)

## Write your own talk

Copy `talks/example.js` to `talks/my-video.js`, edit it, and run `./start.sh my-video` (or open `?talk=my-video`). Save the file while the page is paused and the page reloads it.

```js
window.TALK = {
  title: "Weekly update",
  points: [
    { group: "open", text: "Here is what happened this week.", phrases: ["this week"] },
    { group: "point", label: "What I shipped",
      text: "What I shipped: the thing that is live now, and who it is for.",
      keys: [["shipped", "launched", "released"], ["app", "feature", "version"]],
      ideas: ["Show it on screen for five seconds"] },
    { group: "close", text: "See you next week.", phrases: ["see you next week"] },
  ],
};
```

| Field | What it does |
| --- | --- |
| `group` | `open`, `point`, `takeaway` or `close`. Only `point` counts toward progress and the `1` to `9` keys. |
| `label` | The short name shown big. |
| `text` | The point. Whatever follows `label:` is shown as its description. |
| `keys` | Groups of alternative words. Add the ways the transcriber mishears them. |
| `min` | How many key groups must be heard for the point to count (default 2). |
| `phrases` | Phrases that count on their own. |
| `ideas` | Prompts shown while you are on that point. |
| `extras` | (talk level) Side stories that show up when you mention them. |

Your talks and your takes stay out of git: `.gitignore` keeps only the example.

## Keys

| Key | Action |
| --- | --- |
| Space | Listen / pause |
| `1` to `9` | Mark a point by hand (click works too) |
| `F` | Focus view (`Esc` exits) |
| `T` | Floating strip (Chrome and Brave keep it on top) |
| `M` | Mic test: levels, a 5-second test with advice, hear yourself live |
| `S` | Save the take |
| `N` | New take |
| `R` | Record (Mac app) |

## The Mac app

```bash
bash mac/build.sh                  # builds ~/Applications/Unscripted.app (needs the Xcode Command Line Tools)
open -a Unscripted --args my-video
```

A see-through window (`Cmd+[` and `Cmd+]` for more or less see-through, `Cmd+B` blur behind, `Cmd+Shift+T` always on top) with your Mac's camera beside the current point. It starts the listener by itself. **Record** saves `~/Movies/Unscripted/<talk>/take-<time>.mov` with a `.txt` and a `.json` beside it; the JSON has `video_sentences` and `video_points` in video time, so an editor can jump straight to each point.

## Saved takes

**Save** writes `takes/<talk>/<time>.txt` and `.json`: the transcript with each point marked where you hit it, then the checklist.

```text
Weekly update · 12/14/2026, 9:41:07 AM

== Here is what happened this week. (0:00) ==
[0:00] Hey, here is what happened this week
== What I shipped (0:02) ==
[0:02] First, I shipped the new version of the app on Monday, and 20 people signed up

Points:
[x] Here is what happened this week. · 0:00
[x] What I shipped · 0:02
[ ] What broke
...
```

## How matching works

Text is lowercased with accents and punctuation dropped. A point counts when one of its `phrases` is heard, or words from at least `min` of its `keys` groups, within the last two sentences plus the one in progress. Words of six letters or more also match by their stem. One sentence counts once per point, the strongest match becomes the current point, and each point is stamped with the start time of the sentence that hit it. It is all in [`core.js`](core.js), with no dependencies.

The listener ([`listener.py`](listener.py)) sends a sentence to Whisper when you pause, drops audio that never reaches a voice threshold, and filters the phrases Whisper invents in silence ("Thanks for watching", repeated loops, the vocabulary read back).

## Privacy

- The listener binds `127.0.0.1` and checks the `Host` and `Origin` of every request, so other websites in your browser cannot call it.
- No analytics and no network calls, except the one-time model download from Hugging Face.
- Takes are plain files in `takes/` and `~/Movies/Unscripted/`.

## Development

```bash
node --test tests/                      # matching, talk files, page wiring (no dependencies)
python3 -m unittest discover tests      # listener: voice gate, filters, mic advice, server guards
python3 listener.py --file talk.wav     # feed a 16 kHz mono wav instead of the microphone
```

Open the page with `?test=1` to type instead of talking.

## License

[MIT](LICENSE). Made by [@kalaniandrez](https://github.com/kalaniandrez).
