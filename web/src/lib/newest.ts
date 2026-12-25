/**
 * Two requests can run at the same time, and the older one can answer later. It must not bring
 * back an older state. So call the result before each request, and what it returns afterwards:
 * it says whether this is still the newest request.
 */
export function createNewest(): () => () => boolean {
  let newest = 0;
  return () => {
    newest += 1;
    const mine = newest;
    return () => mine === newest;
  };
}
