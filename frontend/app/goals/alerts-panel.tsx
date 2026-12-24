"use client";

export type Alerts = {
  active: { kind: string; key: string; detail: string }[];
  not_checked: { kind: string; reason: string }[];
  accounts: { id: string; name: string; purpose: string }[];
  notifications: {
    channel: "email" | "mac" | null;
    enabled: boolean;
    quiet_hours: string | null;
  };
};

const KIND: Record<string, string> = {
  concentration: "Too much in one holding",
  drift: "Mix outside its target range",
  fall: "Sharp fall in one holding",
  drawdown: "Fall from the peak",
  goal: "Goal pace",
  data: "Data problem",
};
const PURPOSE = {
  CORE: "Core",
  EXPLORATION: "Exploration",
  CASH_RESERVE: "Cash reserve",
  RETIREMENT: "Retirement",
  OTHER: "Other",
};

export default function AlertsPanel({
  alerts,
  busy,
  post,
}: Readonly<{
  alerts: Alerts;
  busy: boolean;
  post: (path: string, body: unknown, done: string) => void;
}>) {
  const { active, not_checked, accounts, notifications } = alerts;
  const email = notifications.channel === "email";
  const name = email ? "Email alerts" : "Mac notifications";
  return (
    <section className="panel">
      <h2>Alerts</h2>
      {active.length > 0 ? (
        <ul className="notice notice-warning" aria-label="Active alerts">
          {active.map((a) => (
            <li key={`${a.kind}:${a.key}`}>
              <strong>! {KIND[a.kind] ?? a.kind}.</strong> {a.detail}
            </li>
          ))}
        </ul>
      ) : (
        <p>
          {not_checked.length > 0
            ? "No alerts from the checks that ran."
            : "✓ No alerts. Every check ran."}
        </p>
      )}
      {not_checked.length > 0 && (
        <>
          <p>Not checked:</p>
          <ul aria-label="Not checked">
            {not_checked.map((n) => (
              <li key={n.kind}>
                {KIND[n.kind] ?? n.kind}: {n.reason}
              </li>
            ))}
          </ul>
        </>
      )}
      <p>
        Alerts compare your records with the limits in your investment policy
        and goal. They are not advice to buy or sell.
      </p>
      {accounts.length > 0 && (
        <details open={not_checked.some((n) => n.kind === "drift")}>
          <summary>Purpose of each account</summary>
          {accounts.map((a) => (
            <p key={a.id}>
              <label>
                <span translate="no">{a.name}</span>{" "}
                <select
                  value={a.purpose}
                  disabled={busy}
                  onChange={(e) =>
                    post(
                      `accounts/${a.id}/purpose`,
                      { purpose: e.target.value },
                      "Account purpose saved.",
                    )
                  }
                >
                  {Object.entries(PURPOSE).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            </p>
          ))}
        </details>
      )}
      {notifications.channel ? (
        <>
          <button
            disabled={busy}
            onClick={() =>
              post(
                "notifications",
                {
                  enabled: !notifications.enabled,
                  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                },
                notifications.enabled
                  ? `${name} are off.`
                  : `${name} are on.`,
              )
            }
          >
            {notifications.enabled
              ? `Turn off ${name}`
              : `Turn on ${name}`}
          </button>{" "}
          <button
            disabled={busy}
            onClick={() =>
              post(
                "notifications/test",
                {},
                email
                  ? "Test sent. If it does not arrive, look in your spam folder."
                  : "Test sent. If nothing appeared, allow notifications for Script Editor in System Settings.",
              )
            }
          >
            Send a test
          </button>
          {notifications.enabled && (
            <p>
              Sent while CompoundOS is running{email ? "" : " on this Mac"},
              except {notifications.quiet_hours}. An alert that lasts is repeated once
              a week.
            </p>
          )}
        </>
      ) : (
        <p>
          Notifications need CompoundOS to run on a Mac, or email settings on
          the server.
        </p>
      )}
    </section>
  );
}
