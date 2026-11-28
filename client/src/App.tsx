import { FormEvent, useEffect, useState } from "react";
import { Ide } from "./Ide";

function authHeaders(): HeadersInit {
  const token = localStorage.getItem("nexus-token") || "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function api(url: string, body?: unknown): Promise<Response> {
  return fetch(url, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function App() {
  const [signedIn, setSignedIn] = useState(false);
  const [email, setEmail] = useState("owner@nexus.local");
  const [password, setPassword] = useState("");
  const [signError, setSignError] = useState("");

  useEffect(() => {
    api("/api/auth/me").then((response) => {
      if (response.ok) setSignedIn(true);
    });
  }, []);

  async function signIn(event: FormEvent) {
    event.preventDefault();
    setSignError("");
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await response.json();
    if (!response.ok) {
      setSignError(data.error || "Sign-in failed.");
      return;
    }
    localStorage.setItem("nexus-token", data.token);
    setSignedIn(true);
  }

  if (!signedIn) {
    return (
      <main className="gate">
        <form onSubmit={signIn}>
          <p className="mark">N</p>
          <p className="brand">NEXUS AI</p>
          <h1>Welcome back</h1>
          <p>Sign in to the assistant on this computer.</p>
          <label>
            Email
            <input value={email} onChange={(event) => setEmail(event.target.value)} type="email" />
          </label>
          <label>
            Password
            <input value={password} onChange={(event) => setPassword(event.target.value)} type="password" />
          </label>
          {signError ? <p className="error">{signError}</p> : null}
          <button type="submit">Sign in</button>
        </form>
      </main>
    );
  }

  return (
    <Ide
      onSignOut={() => {
        localStorage.removeItem("nexus-token");
        setSignedIn(false);
      }}
    />
  );
}
