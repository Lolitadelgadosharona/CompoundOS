"use client";
import { LanguageSwitch } from "../../components/language";
import { useState } from "react";

export default function SignInClient({ next }: Readonly<{ next: string }>) {
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const signIn = async (form: HTMLFormElement) => {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth/session", {
        method: "POST",
        headers: { "X-API-Key": String(new FormData(form).get("key")).trim() },
      });
      if (response.ok) {
        window.location.assign(next);
        return;
      }
      setError(
        response.status === 401
          ? "That key is not valid."
          : `Sign-in failed (${response.status}).`,
      );
    } catch {
      setError("CompoundOS did not answer. Check your connection.");
    }
    setBusy(false);
  };
  return (
    <main className="shell goals">
      <h1>Sign in to CompoundOS</h1>
      <section className="panel">
        <form
          className="goal-form"
          onSubmit={(e) => {
            e.preventDefault();
            void signIn(e.currentTarget);
          }}
        >
          {/* Lets a password manager save and fill the key. */}
          <input
            type="text"
            name="username"
            autoComplete="username"
            defaultValue="owner"
            hidden
            readOnly
          />
          <label>
            Owner key
            <input
              name="key"
              type="password"
              autoComplete="current-password"
              required
            />
          </label>
          <button className="primary-button" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        {error && (
          <p className="notice notice-warning" role="alert">
            {error}
          </p>
        )}
        <p>You stay signed in for eight hours.</p>
        <LanguageSwitch />
      </section>
    </main>
  );
}
