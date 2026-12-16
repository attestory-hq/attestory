// What the game says about a player's score: "do you need Attestory?"
// A perfect score earns the title, and the reminder that Attestory would
// have been quicker; anything less, a gentle dig at the ego. Inlined into
// the game pages by scripts/build_race.py and build_quick.py.
// Attestory's check takes under a second: the saving counts it as one.
function verdict(score, total, seconds) {
  const clock = s => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  const saved = clock(Math.max(seconds - 1, 0));
  if (score === total) return {
    badge: "🏆 Excel master",
    title: "Flawless. You’re a true Excel master.",
    line: "You got all " + total + " right. So did Attestory, in under a second: it would have saved you about " + saved + ". Masters delegate.",
    cta: "Save yourself the " + clock(seconds) + " next time →",
  };
  if (score === total - 1) return {
    badge: "🥈 Nearly a master",
    title: "So close. One slipped through.",
    line: "That’s the one that ends up in the board pack. Attestory got all " + total + " right in under a second.",
    cta: "Get a second pair of eyes →",
  };
  if (score * 2 >= total) return {
    badge: "🤔 Excel optimist",
    title: score + " out of " + total + ". Brave.",
    line: "Some of these would have reached your CFO. Attestory got every one right, in under a second.",
    cta: "Get a second pair of eyes →",
  };
  return {
    badge: "🫣 Needs Attestory",
    title: score + " out of " + total + ". We won’t tell your manager.",
    line: "Good news: there’s a tool for exactly this. Attestory got all " + total + " right in under a second" +
      (score ? ", including the " + (total - score) + " you missed." : ". None for you, but admitting it is the first step."),
    cta: "Check your workbooks before anyone else does →",
  };
}
