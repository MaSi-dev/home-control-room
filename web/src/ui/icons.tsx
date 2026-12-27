import type { ComponentChildren } from "preact";

/** Our own small icons on a grid of 24. They are decoration: a text always stands beside them. */
function Icon({ children, class: name = "" }: { children: ComponentChildren; class?: string }) {
  return (
    <svg
      class={`icon ${name}`}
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

/** A house with a scale: the sign of the app. */
export const Mark = () => (
  <svg class="mark" viewBox="0 0 48 48" aria-hidden="true" focusable="false">
    <path
      class="mark-house"
      d="M24 5 43 20.5V41a2.5 2.5 0 0 1-2.5 2.5h-33A2.5 2.5 0 0 1 5 41V20.5Z"
    />
    <path class="mark-scale" d="M13 33h22M13 33v-4M24 33v-4M35 33v-4" />
    <path class="mark-pointer" d="m29.5 25.5-3.8-6.6h7.6Z" />
  </svg>
);

export const RoomsIcon = () => (
  <Icon>
    <path d="M4 10.5 12 4l8 6.5V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1Z" />
    <path d="M12 20v-7M4 13h16" />
  </Icon>
);
export const UsersIcon = () => (
  <Icon>
    <circle cx="9" cy="8.5" r="3.5" />
    <path d="M2.5 20c.4-3.6 3-5.5 6.5-5.5s6.1 1.9 6.5 5.5M16 5.3a3.5 3.5 0 0 1 0 6.4M18 14.9c2 .8 3.2 2.5 3.5 5.1" />
  </Icon>
);
export const LogIcon = () => (
  <Icon>
    <path d="M9 6h11M9 12h11M9 18h7M4 6h.01M4 12h.01M4 18h.01" />
  </Icon>
);
export const AccountIcon = () => (
  <Icon>
    <path d="M4 7h9M19 7h1M4 17h1M11 17h9" />
    <circle cx="16" cy="7" r="2.5" />
    <circle cx="8" cy="17" r="2.5" />
  </Icon>
);
export const TicketIcon = () => (
  <Icon>
    <path d="M4 7a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v3a2 2 0 0 0 0 4v3a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-3a2 2 0 0 0 0-4ZM14.5 6v2M14.5 11v2M14.5 16v2" />
  </Icon>
);
export const BackIcon = () => (
  <Icon>
    <path d="m14.5 5-7 7 7 7" />
  </Icon>
);
export const CheckIcon = () => (
  <Icon>
    <path d="m5 12.5 4.5 4.5L19 7.5" />
  </Icon>
);
export const WarningIcon = () => (
  <Icon>
    <path d="M12 4 2.8 19.5h18.4ZM12 10v4.5M12 17h.01" />
  </Icon>
);
/** Waves with a line through them. */
export const SilentIcon = () => (
  <Icon>
    <path d="M8.5 15.5a5 5 0 0 1 0-7M15.5 8.5a5 5 0 0 1 0 7M5.5 18.5a9.2 9.2 0 0 1 0-13M18.5 5.5a9.2 9.2 0 0 1 0 13M12 12h.01M4 4l16 16" />
  </Icon>
);
export const NoDataIcon = () => (
  <Icon>
    <circle cx="12" cy="12" r="8" stroke-dasharray="3 3.3" />
  </Icon>
);
const BULB = "M9.5 17.5v-1.6a5.5 5.5 0 1 1 5 0v1.6ZM10 20.5h4";
export const LightOnIcon = () => (
  <Icon>
    <path d={BULB} />
    <path d="M12 2.5v1M4.5 6l.9.5M19.5 6l-.9.5M3.5 12h1M19.5 12h1" />
  </Icon>
);
export const LightOffIcon = () => (
  <Icon>
    <path d={BULB} />
  </Icon>
);
/** A lamp with a line through it. */
export const LightUnknownIcon = () => (
  <Icon>
    <path d={BULB} />
    <path d="m4 4 16 16" />
  </Icon>
);
export const DropIcon = () => (
  <Icon>
    <path d="M12 3.5c3.5 4.2 5.5 7.2 5.5 10a5.5 5.5 0 0 1-11 0c0-2.8 2-5.8 5.5-10Z" />
  </Icon>
);
/** Three bars, and as many are filled as the level says. */
export const LevelIcon = ({ level }: { level: 1 | 2 | 3 }) => (
  <Icon>
    {[1, 2, 3].map((bar) => (
      <rect
        key={bar}
        x={bar * 6.5 - 3.5}
        y={18.5 - bar * 4.5}
        width="4.5"
        height={bar * 4.5 + 1}
        rx="1"
        fill={bar <= level ? "currentColor" : "none"}
      />
    ))}
  </Icon>
);
export const OfflineIcon = () => (
  <Icon>
    <path d="M7 18h9.5M19.8 16.2A4 4 0 0 0 17 9.5a6 6 0 0 0-8.3-3M6.3 8.6A6 6 0 0 0 6 10a4 4 0 0 0 1 8M4 4l16 16" />
  </Icon>
);
export const PlusIcon = () => (
  <Icon>
    <path d="M12 5v14M5 12h14" />
  </Icon>
);

/** The filling shows the charge. */
export const BatteryIcon = ({ level }: { level: number }) => (
  <Icon>
    <rect x="2.5" y="7" width="16.5" height="10" rx="2" />
    <path d="M21.5 10.5v3" />
    <rect
      x="5"
      y="9.5"
      width={(Math.max(0, Math.min(100, level)) / 100) * 11.5}
      height="5"
      rx=".5"
      fill="currentColor"
      stroke="none"
    />
  </Icon>
);
