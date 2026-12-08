import stork from "./stork.png";

/** The stork mark; size it from the parent's CSS. */
export function Logo() {
  return <img class="stork-logo" src={stork} alt="" />;
}
