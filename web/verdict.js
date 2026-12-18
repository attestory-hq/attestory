// What the game says about a player's score: "do you need Attestory?"
// A perfect score earns the title, and the reminder that Attestory would
// have been quicker; anything less, a gentle dig at the ego. Inlined into
// the game pages by scripts/build_quick.py.
// Attestory's check takes under a second: the saving counts it as one.
function verdict(score, total, seconds) {
  const clock = s => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  const saved = clock(Math.max(seconds - 1, 0));
  const v = tier(score, total, seconds, clock, saved);
  // The post a player shares: a boast, or a joke at their own expense,
  // always ending in a dare. squares: 🟩🟥 per answer; tag: e.g. the day.
  v.brag = (squares, url, tag) => [
    v.boast + (tag ? " · " + tag : ""),
    squares,
    v.dare + " " + url,
  ].join("\n");
  return v;
}

function tier(score, total, seconds, clock, saved) {
  const result = score + "/" + total + " in " + clock(seconds);
  if (score === total) return {
    button: "Brag about it",
    boast: "🏆 Certified Excel master: " + result + ".",
    dare: "Attestory matched me in under a second. Nobody else has yet. Think you can?",
    badge: "🏆 Excel master",
    title: "Flawless. You’re a true Excel master.",
    line: "You got all " + total + " right. So did Attestory, in under a second: it would have saved you about " + saved + ". Masters delegate.",
    cta: "Save yourself the " + clock(seconds) + " next time →",
  };
  if (score === total - 1) return {
    button: "Bet your team can’t beat it",
    boast: "🥈 " + result + ". One formula got me.",
    dare: "Bet it gets you too:",
    badge: "🥈 Nearly a master",
    title: "So close. One slipped through.",
    line: "That’s the one that ends up in the board pack. Attestory got all " + total + " right in under a second.",
    cta: "Get a second pair of eyes →",
  };
  if (score * 2 >= total) return {
    button: "Dare your team",
    boast: "🤔 " + result + ". Excel won this round.",
    dare: "Can you beat me?",
    badge: "🤔 Excel optimist",
    title: score + " out of " + total + ". Brave.",
    line: "Some of these would have reached your CFO. Attestory got every one right, in under a second.",
    cta: "Get a second pair of eyes →",
  };
  return {
    button: "Dare your team to do worse",
    boast: "🫣 " + result + ". Turns out I need Attestory.",
    dare: "Do you?",
    badge: "🫣 Needs Attestory",
    title: score + " out of " + total + ". We won’t tell your manager.",
    line: "Good news: there’s a tool for exactly this. Attestory got all " + total + " right in under a second" +
      (score ? ", including the " + (total - score) + " you missed." : ". None for you, but admitting it is the first step."),
    cta: "Check your workbooks before anyone else does →",
  };
}

// The point of the game, under every score: five formulas took thought;
// a real workbook has thousands, and Attestory reads every one.
const COVERAGE = "Five formulas, and you had to think. A real workbook has thousands across a dozen tabs. " +
  "Attestory checks every one, every time.";

// Phones open their own share menu; elsewhere the post is copied. No
// links to social sites: nothing leaves the page unless the player pastes it.
async function shareResult(text, button, label) {
  if (navigator.share && matchMedia("(pointer: coarse)").matches) {
    try { await navigator.share({text}); return; } catch (error) { if (error.name === "AbortError") return; }
  }
  try { await navigator.clipboard.writeText(text); }
  catch { const box = document.getElementById("share"); box.select(); document.execCommand("copy"); }
  button.textContent = "Copied: paste it anywhere";
  setTimeout(() => button.textContent = label, 2500);
}

