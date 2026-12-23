import Link from "next/link";
import OwnerDashboard from "../components/owner/dashboard";

export default function HomePage() {
  if (process.env.COMPOUNDOS_PREVIEW_MODE === "true") return <OwnerDashboard />;
  return (
    <main className="shell">
      <h1>CompoundOS</h1>
      <p>Local household discipline workspace.</p>
      <nav className="home-actions" aria-label="CompoundOS workspaces">
        <Link className="primary-link" href="/household">
          Open household profile
        </Link>
        <Link href="/goals">Open Goal Progress</Link>
        <Link href="/ideas">Open Rebalancing and Growth Ideas</Link>
        <Link href="/investment">Open Dashboard / Investment Workspace</Link>
        <Link href="/policy">Open Investment Policy</Link>
        <Link href="/portfolio">Open Portfolio</Link>
        <Link href="/decisions">Open Decision Journal</Link>
        <Link href="/guardian">Open Guardian Monitoring</Link>
        <Link href="/automation">Open Automation</Link>
        <Link href="/committee">Open AI Investment Committee</Link>
        <Link href="/health">Open Health Dashboard</Link>
        <Link href="/notifications">Open Notifications</Link>
      </nav>
    </main>
  );
}
