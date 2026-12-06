import { createResource, createSignal } from "solid-js";
import { render } from "solid-js/web";

const [nonce, setNonce] = createSignal<string | null>(null);

async function status() {
  const response = await fetch("/api/status", { credentials: "same-origin" });
  if (!response.ok) return { state: "locked" };
  return response.json();
}

function App() {
  const [data] = createResource(status);
  return (
    <main>
      <h1>downcroc</h1>
      <p>Browser client</p>
      <p>State: {data()?.state ?? data()?.sending?.state ?? "loading"}</p>
      <button
        onClick={async () => {
          const response = await fetch("/api/ui/handoff", { method: "POST", credentials: "same-origin" });
          const body = await response.json();
          setNonce(body.nonce ?? null);
          if (body.nonce) window.location.href = `/login?nonce=${body.nonce}`;
        }}
      >
        Sign in
      </button>
      <p>{nonce()}</p>
    </main>
  );
}

render(() => <App />, document.getElementById("app")!);
