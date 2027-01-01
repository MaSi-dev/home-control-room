import { useStore } from "../../src/lib/store.ts";
import { CHOICES, choose, type Demo, demo } from "./demo.ts";
import { texts } from "./texts.ts";

/**
 * Chooses the time, the state of the home and so on. The real app has nothing like this. On a phone
 * it is closed and takes no space, so the first screen is the real first screen.
 */
export function DemoBar() {
  const current = useStore(demo);
  const { demo: t, time } = texts[current.lang];
  return (
    <details class="demo-bar" open={matchMedia("(min-width: 56rem)").matches}>
      <summary>{t.button}</summary>
      <form aria-label={t.label}>
        <Choice name="time" label={t.time} names={time} value={current.time} />
        <Choice name="air" label={t.air} names={t.airs} value={current.air} />
        <Choice name="rooms" label={t.rooms} names={t.counts} value={current.rooms} />
        <Choice
          name="lang"
          label={t.language}
          names={{ en: "English", de: "Deutsch" }}
          value={current.lang}
        />
      </form>
    </details>
  );
}

function Choice<Name extends keyof Demo>(props: {
  name: Name;
  label: string;
  names: Record<Demo[Name], string>;
  value: Demo[Name];
}) {
  const { name, label, names, value } = props;
  const values = CHOICES[name] as readonly string[] as readonly Demo[Name][];
  return (
    <label>
      <span>{label}</span>
      <select
        name={name}
        value={value}
        onChange={(event) =>
          choose({ [name]: event.currentTarget.value as Demo[Name] } as Partial<Demo>)
        }
      >
        {values.map((one) => (
          <option key={one} value={one}>
            {names[one]}
          </option>
        ))}
      </select>
    </label>
  );
}
