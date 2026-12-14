// A sample talk: a one-minute weekly update. Open it with ?talk=example.
// Make your own: copy this file to talks/<name>.js (lowercase letters, digits and dashes) and open ?talk=<name>.
// Your talks stay on your machine: .gitignore keeps everything in talks/ except this example.
//
// Each point:
//   group    "open" | "point" | "takeaway" | "close"   (only "point" counts toward progress and the 1-9 keys)
//   label    the short name shown big ("point" items)
//   text     the point itself. For a "point", anything after "label:" in the first 40 characters is the description.
//   keys     groups of words. Each group is a list of alternatives, including ways the transcriber mishears them.
//   min      how many key groups must be heard for the point to count (default 2)
//   phrases  phrases that count on their own
//   ideas    things to add if you run dry on that point
// extras: stories you could also mention; they show up when you say their words, or as suggestions.

window.TALK = {
  title: "Weekly update",
  subtitle: "talking points",
  note: "Speak in your own words. Open with one line, cover the points in any order, end with one takeaway.",
  points: [
    { group: "open", text: "Here is what happened this week.",
      phrases: ["this week"], keys: [["week", "weekly"], ["happened", "update", "recap"]] },

    { group: "point", label: "What I shipped", text: "What I shipped: the thing that is live now, and who it is for.",
      phrases: ["i shipped", "we shipped", "i launched", "we launched"],
      keys: [["shipped", "launched", "released", "finished", "published", "built"], ["live", "new", "feature", "version", "project", "app"]],
      ideas: ["Show it on screen for five seconds", "One number: users, minutes saved, or sales", "Who asked for it"] },

    { group: "point", label: "What broke", text: "What broke: one thing that went wrong and how I fixed it.",
      phrases: ["went wrong", "it broke"],
      keys: [["broke", "broken", "bug", "crashed", "failed", "mistake", "wrong"], ["fixed", "fix", "solved", "learned", "workaround"]],
      ideas: ["What it cost you: an hour, a day, a client", "The fix in one sentence"] },

    { group: "point", label: "A number", text: "A number: one metric that moved, up or down.",
      phrases: ["the number"],
      keys: [["users", "views", "sales", "followers", "subscribers", "downloads", "revenue", "signups"], ["went up", "went down", "grew", "dropped", "doubled", "percent", "increase", "decrease"]],
      ideas: ["Compare it to last week", "Why you think it moved"] },

    { group: "point", label: "Something I learned", text: "Something I learned: a lesson I would tell my past self.",
      phrases: ["i learned", "lesson"],
      keys: [["learned", "realized", "figured", "noticed", "discovered"], ["lesson", "tip", "past self", "advice", "next time"]],
      ideas: ["Where you learned it: a book, a mistake, a person", "What you would do differently"] },

    { group: "takeaway", text: "If you remember one thing from this video, make it this.",
      phrases: ["one thing", "remember"], keys: [["remember", "takeaway"], ["one thing", "this video"]] },

    { group: "close", text: "That's it for this week. See you next week.",
      phrases: ["see you next week", "that's it for this week"], keys: [["that's it", "wrap", "done"], ["next week", "see you", "next time"]] },
  ],
  extras: [
    { text: "A small win you almost forgot", keys: [["win", "proud", "small thing"]] },
    { text: "Someone who helped you this week", keys: [["helped", "thanks to", "shout out"]] },
    { text: "A tool you started using", keys: [["tool", "app", "started using"]] },
  ],
};
