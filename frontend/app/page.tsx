import OwnerDashboard from "../components/owner/dashboard";
import OverviewClient from "./overview-client";

export default function HomePage() {
  if (process.env.COMPOUNDOS_PREVIEW_MODE === "true") return <OwnerDashboard />;
  return <OverviewClient />;
}
