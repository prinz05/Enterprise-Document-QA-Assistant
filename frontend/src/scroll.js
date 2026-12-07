/** True when a scrolling box is at, or within a few pixels of, its bottom edge. */
export function isNearBottom({ scrollHeight, scrollTop, clientHeight }, slack = 40) {
  return scrollHeight - scrollTop - clientHeight <= slack;
}
