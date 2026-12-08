// Drawing the list of workbooks in use, without falling behind.
//
// Each save, check and timeout says the status changed. With hundreds of
// workbooks in use at once (a first OneDrive sync), drawing the whole list
// for every one left the window no time for the checks, which run on the
// same thread. `coalesced(draw)` draws one at a time, at most once every
// `everyMs`; changes that arrive meanwhile are drawn together by the next.

export function coalesced(draw, everyMs = 250) {
  let drawing = false;
  let again = false;
  const changed = () => {
    if (drawing) {
      again = true;
      return;
    }
    drawing = true;
    Promise.resolve().then(draw).catch(() => {}).finally(() => setTimeout(() => {
      drawing = false;
      if (again) {
        again = false;
        changed();
      }
    }, everyMs));
  };
  return changed;
}
