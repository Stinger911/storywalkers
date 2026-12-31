import { onCleanup, onMount } from "solid-js";

// Import order matters: studentTheme.css overrides rules shared with the onboarding.
import "../start/startTheme.css";
import "./studentTheme.css";

const THEME_CLASS = "student-theme";
let mounted = 0;

/**
 * Applies the onboarding look to the student area while the calling component is mounted.
 * The class sits on <body>, not on the layout, because dialogs, select lists and toasts are
 * rendered in portals outside of it. Counted: on navigation the next page may mount before
 * the previous one is disposed.
 */
export function useStudentTheme() {
  let active = false;
  onMount(() => {
    active = true;
    mounted += 1;
    document.body.classList.add(THEME_CLASS);
  });
  onCleanup(() => {
    if (!active) return;
    mounted -= 1;
    if (mounted === 0) document.body.classList.remove(THEME_CLASS);
  });
}
