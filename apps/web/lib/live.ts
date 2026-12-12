/** Live-mode helpers shared by the poll endpoint and the student view. */
export const LIVE_POLL_MS = 2000;

export function liveEtag(currentSlide: number | null): string {
  return `"live-${currentSlide ?? "off"}"`;
}
