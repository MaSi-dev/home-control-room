import type { ComponentChildren } from "preact";

/** The few signs that the real app does not have yet, on the same grid of 24. */
function Icon({ children }: { children: ComponentChildren }) {
  return (
    <svg
      class="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.75"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

export const SunIcon = () => (
  <Icon>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4" />
  </Icon>
);
export const LowSunIcon = () => (
  <Icon>
    <path d="M7.5 16a4.5 4.5 0 0 1 9 0M3 16h1.5M19.5 16H21M12 7V5M5.6 9.6 7 11M18.4 9.6 17 11M6 20h12" />
  </Icon>
);
export const MoonIcon = () => (
  <Icon>
    <path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10Z" />
  </Icon>
);
export const MistIcon = () => (
  <Icon>
    <path d="M4 8h10M17.5 8H20M4 12h3M10.5 12H20M4 16h12M19.5 16h.5" />
  </Icon>
);
export const ClearIcon = () => (
  <Icon>
    <path d="M3 17.5 9 9l4 5.5 2.5-3.5L21 17.5M3 20.5h18" />
  </Icon>
);
export const FlagIcon = () => (
  <Icon>
    <path d="M5.5 21V4M5.5 5h13l-2.5 4 2.5 4h-13" />
  </Icon>
);
export const HeatingIcon = () => (
  <Icon>
    <path d="M6 8v10M10 8v10M14 8v10M18 8v10M3.5 10.5h17M3.5 15.5h17M6 18v2M18 18v2M9 5c0-1 1-1 1-2M14 5c0-1 1-1 1-2" />
  </Icon>
);
