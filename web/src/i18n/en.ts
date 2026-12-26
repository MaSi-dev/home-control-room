import type { FailureCode } from "../api/client.ts";
import type {
  MouldRisk,
  Priority,
  Role,
  RoomStatus,
  TicketEntry,
  TicketState,
  TicketStatus,
} from "../api/types.ts";
import type { Signal } from "../lib/rooms.ts";

/**
 * The English texts. `de.ts` must have exactly the same keys, or the type check fails.
 * Texts with a value are functions, so a forgotten value is a type error too.
 */
export const en = {
  appName: "Home Control Room",
  loading: "Loading…",
  retry: "Try again",
  cancel: "Cancel",
  save: "Save",
  saving: "Saving…",
  skipToContent: "Skip to content",

  nav: {
    label: "Main menu",
    overview: "Rooms",
    tickets: "Tickets",
    users: "Users",
    audit: "Log",
    account: "Account",
  },

  login: {
    title: "Log in",
    expired: "Your session has ended. Log in again and carry on where you were.",
    username: "User name",
    passwordLabel: "Password",
    submit: "Log in",
    busy: "Logging in…",
    logout: "Log out",
    loggingOut: "Logging out…",
  },

  password: {
    firstTitle: "Choose your own password",
    firstText: (name: string) =>
      `Hello ${name}! Your password is only temporary. Choose a new one that nobody else knows.`,
    title: "Change password",
    temporary: "Temporary password",
    current: "Current password",
    next: "New password",
    repeat: "Repeat new password",
    rule: "12 characters or more. A few words in a row are easy to remember.",
    show: "Show",
    hide: "Hide",
    showLabel: "Show password",
    submit: "Save new password",
    done: "Your password is changed. All your other devices are logged out.",
    wrongCurrent: "This is not your current password.",
    different: "The two passwords are different.",
    same: "Choose a password that is different from the old one.",
  },

  overview: {
    title: "Rooms",
    allFine: "All rooms are fine",
    attention: (count: number) =>
      count === 1 ? "1 room needs a look" : `${count} rooms need a look`,
    oneIssue: (room: string, issue: string) => `${room}: ${issue}`,
    notUrgent: "Nothing urgent",
    notCurrent: "No current values",
    rooms: (count: number) => (count === 1 ? "1 room" : `${count} rooms`),
    asOf: (time: string) => `as of ${time}`,
    empty: "No rooms yet",
    emptyText: "A room appears here as soon as its sensor sends the first reading.",
  },

  room: {
    title: "Room",
    temperature: "Temperature",
    humidity: "Humidity",
    battery: "Battery",
    batteryLow: "Battery low",
    low: "low",
    signal: "Signal",
    signals: { good: "good", medium: "medium", weak: "weak" } satisfies Record<Signal, string>,
    lastReading: "Last reading",
    justNow: "just now",
    tooHumid: "Too humid",
    dewPoint: "Dew point",
    dewPointNote: "Colder surfaces get wet",
    absoluteHumidity: "Absolute humidity",
    absoluteHumidityNote: "Water in the air",
    back: "All rooms",
    unknown: "This room does not exist",
    unknownText: "Maybe the link is old.",
  },

  mould: {
    risk: (level: string) => `Mould risk: ${level}`,
    levels: { low: "low", medium: "medium", high: "high" } satisfies Record<MouldRisk, string>,
    unknown: "not known",
    surface: (humidity: string) =>
      `We estimate that the air at a cold spot of the wall had a humidity of about ${humidity} on average in the last 24 hours. Mould can grow there from about 80%, and more rarely from 70%.`,
    damp: (hours: number, known: number) =>
      `${
        known === 24
          ? `In ${hours} of the last 24 hours`
          : `In ${hours} of the ${known} hours with readings`
      }, it was 80% or more there. The longer it stays this damp, the higher the risk, even if the average is low.`,
    missing: (known: number) =>
      `We only have readings from ${known} of the last 24 hours. It may have been damper in the others, and then the risk can be higher.`,
    notEnough: (known: number) =>
      `There is not enough data yet. We need readings from at least 12 of the last 24 hours, and so far we have ${known}.`,
    notCurrent: "Right now there are no current and reliable readings for an estimate.",
    estimate:
      "This is an estimate: we do not measure the temperature of the wall. We assume a cold corner as in a newer building when it is 5 °C outside. With old, cold walls the risk can be higher. In summer and in well insulated buildings it is usually lower.",
    advice: {
      title: "What you can do",
      nothing: "You do not have to do anything special.",
      humidNow:
        "This risk is about the last 24 hours, while tickets for high humidity are about the last minutes.",
      look: "Look at the corners of outside walls and behind furniture.",
      expert:
        "If you see mould, or if the risk stays high for days, ask an expert or your landlord for advice.",
      laundry: "Do not dry laundry in this room.",
      furniture: "Leave a gap of a few centimetres between furniture and outside walls.",
      heating: "Heat evenly, also when you use the room only a little.",
      shower:
        "After a shower or after cooking, close the door and open the window, so that the humid air does not spread to other rooms.",
      airingTitle: "Does airing help?",
      airing:
        "Only if the air outside contains less water than the air in the room. The app does not know whether this is so right now. Usually it is, when it is clearly colder outside than inside. Then open the windows wide for a short time, instead of tilting them for hours. On warm, humid summer days, airing can make it worse.",
    },
  },

  heating: {
    title: "Heating",
    temperature: "Temperature at the thermostat",
    target: "Target temperature",
    valve: "Valve",
    valveOpen: (position: string) => `${position} open`,
    valveClosed: "closed",
    valveUnknown: "not known",
    lastMessage: "Last message",
    silent: "The heating has reported nothing for 10 minutes or more. These values are old.",
    note: "The app only shows these values and cannot change them. For this, use the thermostat or the app of its manufacturer. A thermostat is often close to the radiator, so it can show another temperature than the sensor.",
    only: "This room has no humidity sensor. The values come from the heating.",
  },

  lights: {
    title: "Lights",
    on: "on",
    onWith: (brightness: string) => `on, ${brightness}`,
    off: "off",
    notReachable: "not reachable",
    last: (state: string) => `Last known: ${state}`,
    silent:
      "Some lights have reported nothing for 10 minutes or more. Their last known state is old and can be wrong now.",
    note: "The app only shows the lights and cannot switch them. For this, use the light switch, the remote control or the app of the manufacturer. A light that is not reachable often has no power, for example because of a wall switch.",
    only: "This room has no humidity sensor. The app only knows its lights.",
  },

  status: {
    ok: "Sensor OK",
    silent: "Sensor silent",
    suspicious: "Suspicious",
    no_data: "No data",
  } satisfies Record<RoomStatus, string>,
  /** If the values are old, the status is old too. */
  statusOld: "Not current",
  statusHelp: {
    ok: "",
    silent:
      "The sensor has sent nothing for 10 minutes or more. Check its battery and whether it is still in its place.",
    suspicious:
      "Some readings of the last 10 minutes were rejected, because they may be false. You see the last accepted one.",
    no_data: "There is no reading from this room yet.",
  } satisfies Record<RoomStatus, string>,

  issues: {
    suspicious: "suspicious readings",
    no_data: "no data",
    silent: "sensor silent",
    too_humid: "too humid",
    ticket: "open ticket",
    low_battery: "battery low",
  },

  connection: {
    lost: "No connection",
    lostText: "The control room does not answer. I will keep trying.",
    unavailable: "The control room has a problem",
    unavailableText: "It answers, but it cannot read its data right now. I will keep trying.",
    old: "These values are old",
    asOf: (time: string) => `You see the values from ${time}.`,
    offlineTitle: "No connection",
    offlineText: "Are you in your home network? The app connects by itself as soon as it can.",
  },

  update: {
    text: "A new version is ready.",
    action: "Load it now",
  },

  chart: {
    range: "Time range",
    ranges: { "24h": "24 hours", "7d": "7 days", "30d": "30 days" },
    average: "Average",
    spread: "Lowest to highest",
    averageOf: (value: string) => `Average ${value}`,
    fromTo: (from: string, to: string) => `${from} to ${to}`,
    now: "Now",
    averageIn: (step: string) => `Average, ${step}`,
    noReading: "No reading",
    empty: "No readings in this time",
    summary: (name: string, average: string, min: string, max: string) =>
      `${name}: average ${average}, from ${min} to ${max}.`,
    explore: (name: string) => `${name}: read single values`,
    limitOpen: (value: string) => `Too humid above ${value}`,
    limitClose: (value: string) => `Fine again below ${value}`,
    table: "Show as a table",
    tableCaption: { hours: "Values for each hour", days: "Values for each day" },
    time: "Time",
    day: "Day",
  },

  tickets: {
    title: "Tickets",
    one: "Ticket",
    states: { open: "Open", closed: "Closed", all: "All" } satisfies Record<TicketState, string>,
    which: "Which tickets",
    empty: {
      open: "No open tickets",
      closed: "No closed tickets",
      all: "No tickets yet",
    } satisfies Record<TicketState, string>,
    emptyText: "A ticket opens by itself when a room stays too humid.",
    more: "Load more",
    loaded: (count: number) => (count === 1 ? "1 more ticket" : `${count} more tickets`),
    subject: (room: string) => `${room}: too humid`,
    link: (number: string) => `Ticket ${number}`,
    status: {
      new: "New",
      in_progress: "In progress",
      on_hold: "On hold",
      closed: "Closed",
    } satisfies Record<TicketStatus, string>,
    priority: {
      critical: "Critical",
      high: "High",
      medium: "Medium",
      low: "Low",
    } satisfies Record<Priority, string>,
    statusLabel: "Status",
    priorityLabel: "Priority",
    priorityOf: (priority: string) => `Priority: ${priority}`,
    assigneeLabel: "Assignee",
    nobody: "Nobody",
    you: (name: string) => `${name} (you)`,
    openedAt: (when: string) => `Opened ${when}`,
    reopenedAt: (when: string) => `Reopened ${when}`,
    closedAt: (when: string) => `Closed ${when}`,
    dueAt: (when: string) => `Target time ${when}`,
    opened: "Opened",
    reopened: "Reopened",
    closed: "Closed",
    due: "Target time",
    dueNote: "counts from the reopening",
    overdue: "Overdue",
    highest: "Highest humidity",
    limits: "Limits at the opening",
    limitsText: (open: string, close: string, minutes: string) =>
      `Open if the average of ${minutes} is above ${open}, close after ${minutes} below ${close}`,
    back: "All tickets",
    toRoom: "Show the room",
    handle: "Handle the ticket",
    closeHint:
      "If the room is still too humid, a new ticket opens after 12 hours, or earlier if the room was dry in between.",
    closedNote: "This ticket is closed. You can still add comments, or reopen it.",
    reopen: "Reopen the ticket",
    reopenTitle: (number: string) => `Reopen ${number}`,
    reopenText:
      "The ticket is then in progress again, and its target time counts from now. Everyone can read the reason in the history.",
    reason: "Reason",
    reopenSubmit: "Reopen",
    reopenDone: "The ticket is open again.",
    reopenConflict:
      "This ticket was changed in the meantime, and it is closed now. Look at its history, and try again if your reason still fits.",
    saved: "The ticket is saved.",
    nothing: "You have not changed anything yet.",
    conflict:
      "This ticket was changed in the meantime. Look at its new state, and save again if something of yours is missing.",
    conflictClosed:
      "This ticket was closed in the meantime. Your change is not saved. You can still add a comment.",
    conflictOpen:
      "This ticket was already reopened in the meantime. Your reason is not saved. It is in the field for a new comment now, if you want to add it.",
    unavailableAssignee: "This person cannot be chosen any more.",
    history: "History",
    entries: {
      opened: "opened the ticket",
      changed: "changed the ticket",
      comment: "wrote a comment",
      closed: "closed the ticket",
      reopened: "reopened the ticket",
    } satisfies Record<TicketEntry["kind"], string>,
    commentLabel: "New comment",
    send: "Add comment",
    sent: "The comment is added.",
    unknown: "This ticket does not exist",
  },

  limits: {
    title: "Humidity limits",
    text: (open: string, close: string, minutes: string) =>
      `A ticket opens when the average humidity of ${minutes} is above ${open}. It closes when all readings of the same time are below ${close}.`,
    minutes: (count: number) => (count === 1 ? "1 minute" : `${count} minutes`),
    change: "Change limits",
    changeTitle: (room: string) => `Humidity limits: ${room}`,
    openAbove: "Open a ticket above (%)",
    closeBelow: "Close it below (%)",
    duration: "Time for both (minutes)",
    percentRule: (min: number, max: number) =>
      `Use a number from ${min} to ${max}, with one decimal place at most.`,
    minutesRule: (min: number, max: number) => `Use a whole number from ${min} to ${max}.`,
    orderRule: "This must be lower than the limit for opening.",
    note: "To open a ticket, the average of this time counts. To close it, all readings count. The new limits also apply to a ticket that is already open.",
    saved: "The limits are saved.",
  },

  users: {
    title: "Users",
    intro: "Everyone who can log in here.",
    add: "Add user",
    addTitle: "Add a user",
    edit: "Edit",
    editLabel: (name: string) => `Edit ${name}`,
    editTitle: (name: string) => `Edit ${name}`,
    you: "you",
    username: "User name",
    usernameHint:
      "3 to 32 characters: a to z, 0 to 9, dot, dash or underscore. Cannot be changed later.",
    displayName: "Name",
    role: "Role",
    roles: { resident: "Resident", admin: "Admin" } satisfies Record<Role, string>,
    roleHelp: {
      resident: "Sees all rooms and handles tickets.",
      admin: "Can also change limits, manage users and read the log.",
    } satisfies Record<Role, string>,
    active: "Can log in",
    activeHelp: "Without this, the user is inactive and is logged out at once.",
    inactive: "Inactive",
    temporary: "Has a temporary password",
    lastLogin: (when: string) => `Last login ${when}`,
    neverLoggedIn: "Never logged in",
    tempPasswordLabel: "Temporary password",
    tempPasswordHint: "It is only for the first login. After that, a new one must be chosen.",
    generate: "Suggest a password",
    create: "Add user",
    reset: "Reset password",
    resetTitle: (name: string) => `New password for ${name}`,
    resetText: "The old password stops working, and all devices of this user are logged out.",
    resetSubmit: "Set password",
    ownPasswordNote: "You change your own password under Account.",
    ownRoleNote: "If you change your own role, you have to log in again.",
    handOver: (name: string) => `${name} can log in now`,
    handOverText: "Pass this on in person. You will not see the password again.",
    inactiveTitle: (name: string) => `${name} has a new password`,
    inactiveText: (name: string) =>
      `But ${name} is inactive and cannot log in. Activate the user if this should change.`,
    activate: "Activate user",
    copy: "Copy password",
    copied: "Copied",
    done: "Done",
    saved: (name: string) => `${name} is saved.`,
  },

  account: {
    title: "Account",
    language: "Language",
    languages: { en: "English", de: "Deutsch" },
    appearance: "Appearance",
    appearances: { system: "Like the device", light: "Light", dark: "Dark" },
    onThisDevice: "Only on this device.",
  },

  audit: {
    title: "Log",
    intro: "Who changed what, newest first.",
    empty: "Nothing has happened yet",
    more: "Load more",
    loaded: (count: number) => (count === 1 ? "1 more entry" : `${count} more entries`),
    end: "This is the beginning of the log.",
    system: "System",
    user: (id: string) => `User ${id}`,
    room: (id: string) => `Room ${id}`,
    ticket: (id: string) => `Ticket ${id}`,
    actions: {
      "login.succeeded": "logged in",
      "login.failed": "Failed login",
      logout: "logged out",
      "password.changed": "changed the own password",
      "password.reset": "reset a password",
      "user.created": "added a user",
      "user.changed": "changed a user",
      "room.limits_changed": "changed the humidity limits",
      "ticket.opened": "opened a ticket",
      "ticket.changed": "changed a ticket",
      "ticket.commented": "commented on a ticket",
      "ticket.closed": "closed a ticket",
      "ticket.reopened": "reopened a ticket",
      "demo.created": "created the data of this demo",
    },
    details: {
      username: "User name",
      display_name: "Name",
      role: "Role",
      active: "Can log in",
      open_above: "Too humid above",
      close_below: "Fine again below",
      highest_humidity: "Highest humidity",
      minutes: "Minutes",
      room: "Room",
      status: "Status",
      priority: "Priority",
      assignee: "Assignee",
    },
    yes: "yes",
    no: "no",
  },

  forbidden: {
    title: "Only for admins",
    text: "Ask an admin if you need something from this page.",
  },
  notFound: {
    title: "This page does not exist",
    text: "Maybe the link is old.",
  },
  toOverview: "Go to the rooms",

  errors: {
    network: "No connection. Try again in a moment.",
    unexpected: "Something went wrong. Try again.",
    interrupted:
      "The app was in the background before the answer came. Check whether your change was saved.",
    bad_request: "Something went wrong. Try again.",
    not_logged_in: "You are not logged in any more.",
    wrong_login: "User name or password is wrong.",
    forbidden: "You are not allowed to do this.",
    csrf: "This page was too old. Load it again.",
    password_change_required: "Choose your own password first.",
    not_found: "This does not exist any more.",
    username_taken: "This user name is already taken.",
    last_admin:
      "This is the last active admin. Make someone else an admin first, or nobody can manage the users.",
    conflict: "Someone else changed this at the same time. Load the page again.",
    room_has_open_ticket:
      "This room already has another open ticket. Use that one, or close it first.",
    invalid: "Please check the marked fields.",
    too_many_attempts: "Too many attempts. Wait a little and try again.",
    unavailable: "The control room has a problem right now. Try again in a moment.",
  } satisfies Record<FailureCode, string>,
  tooManyAttempts: (minutes: number) =>
    `Too many attempts. Try again in ${minutes === 1 ? "1 minute" : `${minutes} minutes`}.`,

  fields: {
    required: "This is missing.",
    too_short: "This is too short.",
    too_long: "This is too long.",
    invalid: "This is not valid.",
    at_least: (count: number) => `Use at least ${count} characters.`,
    at_most: (count: number) => `Use at most ${count} characters.`,
    username: "Use only a to z, 0 to 9, dot, dash and underscore.",
  },

  roomNames: {
    apartment: "Apartment",
    attic: "Attic",
    balcony: "Balcony",
    basement: "Basement",
    bathroom: "Bathroom",
    bedroom: "Bedroom",
    cellar: "Cellar",
    childrens_room: "Children's room",
    corridor: "Corridor",
    dining_room: "Dining room",
    garage: "Garage",
    garden: "Garden",
    guest_room: "Guest room",
    hall: "Hall",
    hallway: "Hallway",
    kids_room: "Children's room",
    kitchen: "Kitchen",
    laundry_room: "Laundry room",
    living_room: "Living room",
    nursery: "Nursery",
    office: "Office",
    outside: "Outside",
    pantry: "Pantry",
    storage_room: "Storage room",
    study: "Study",
    terrace: "Terrace",
    toilet: "Toilet",
    utility_room: "Utility room",
    winter_garden: "Winter garden",
    workshop: "Workshop",
  },
};

/** Every text of the app. */
export type Dictionary = typeof en;
