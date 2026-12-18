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

// The point of the game: the player's own pace, applied to a workbook of a
// realistic size. An example size, not a claim about typical workbooks.
// Attestory checks a made-up workbook with 5,000 formulas in about a second
// (browser engine) to two (Python) on an older MacBook: "a few seconds".
const SCALE = 5000;
function atScale(seconds, total) {
  const each = Math.max(seconds, 1) / total, all = Math.round(each * SCALE);
  const hours = all / 3600, minutes = Math.round(all / 60);
  const long = hours >= 1.5 ? "about " + Math.round(hours) + " hours"
    : hours >= 1 ? "about an hour"
    : "about " + minutes + " minute" + (minutes === 1 ? "" : "s");
  return "At your pace, a workbook with " + SCALE.toLocaleString("en-US") + " formulas would take you " + long +
    ". Attestory checks one that size in a few seconds.";
}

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

