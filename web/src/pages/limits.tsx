import { useState } from "preact/hooks";
import type { HumidityLimits, Room } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { LIMITS, readLimits } from "../lib/fields.ts";
import { replaceRoom } from "../state/rooms.ts";
import { api } from "../state/session.ts";
import { Dialog, DialogButtons } from "../ui/dialog.tsx";
import { Field, type FieldErrors, Form, useAction } from "../ui/form.tsx";

type Name = keyof HumidityLimits;

/** Only for admins. */
export function LimitsDialog(props: {
  room: Room;
  name: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t, format } = useLanguage();
  const { limits } = props.room;
  const [typed, setTyped] = useState<Record<Name, string>>({
    open_above: format.axisNumber(limits.open_above),
    close_below: format.axisNumber(limits.close_below),
    minutes: String(limits.minutes),
  });
  const action = useAction();
  const values = readLimits(typed);

  function check(): FieldErrors {
    const errors: FieldErrors = {};
    const { min, max } = LIMITS.humidity;
    for (const name of ["open_above", "close_below"] as const) {
      if (values[name] === null) errors[name] = t.limits.percentRule(min, max);
    }
    if (values.minutes === null) {
      errors.minutes = t.limits.minutesRule(LIMITS.minutes.min, LIMITS.minutes.max);
    }
    const { open_above, close_below } = values;
    if (open_above !== null && close_below !== null && close_below >= open_above) {
      errors.close_below = t.limits.orderRule;
    }
    return errors;
  }

  const field = (name: Name, label: string, errors: FieldErrors) => (
    <Field
      label={label}
      name={name}
      autoComplete="off"
      inputMode={name === "minutes" ? "numeric" : "decimal"}
      value={typed[name]}
      onValue={(value) => setTyped({ ...typed, [name]: value })}
      error={errors[name]}
    />
  );

  return (
    <Dialog title={t.limits.changeTitle(props.name)} busy={action.busy} onClose={props.onClose}>
      <Form
        action={action}
        check={check}
        // The form is only sent when all three are numbers.
        send={async () => {
          replaceRoom(await api.setLimits(props.room.id, values as HumidityLimits));
        }}
        onDone={props.onDone}
      >
        {(errors) => (
          <>
            {field("open_above", t.limits.openAbove, errors)}
            {field("close_below", t.limits.closeBelow, errors)}
            {field("minutes", t.limits.duration, errors)}
            <p class="hint">{t.limits.note}</p>
            <DialogButtons busy={action.busy} submit={t.save} onClose={props.onClose} />
          </>
        )}
      </Form>
    </Dialog>
  );
}
