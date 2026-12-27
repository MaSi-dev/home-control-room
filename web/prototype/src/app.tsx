import { useEffect, useState } from "preact/hooks";
import { useStore } from "../../src/lib/store.ts";
import { apply, demo, showsBar } from "./demo.ts";
import { DemoBar } from "./demo-bar.tsx";
import { HouseHome } from "./house.tsx";
import { RidgesHome } from "./ridges.tsx";
import { useHome } from "./view.ts";

apply();

export function App() {
  const { design } = useStore(demo);
  const [later, setLater] = useState(false);

  // Only the home screen exists in step 1. Its links already have the addresses of the real app.
  useEffect(() => {
    let timer = 0;
    const leave = () => {
      if (location.hash === "" || location.hash === "#/") return;
      history.replaceState(null, "", location.pathname + location.search);
      setLater(true);
      clearTimeout(timer);
      timer = window.setTimeout(() => setLater(false), 3500);
    };
    window.addEventListener("hashchange", leave);
    return () => window.removeEventListener("hashchange", leave);
  }, []);

  return (
    <>
      {showsBar && <DemoBar />}
      {design === "house" ? <HouseHome /> : <RidgesHome />}
      <Later shown={later} />
    </>
  );
}

function Later({ shown }: { shown: boolean }) {
  const { own } = useHome();
  return (
    <p class={`later ${shown ? "shown" : ""}`} role="status">
      {shown ? own.demo.later : ""}
    </p>
  );
}
