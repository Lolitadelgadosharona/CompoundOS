import InvestmentClient from "./investment-client";

// Read when the page is opened: only a server has sign-in.
export const dynamic = "force-dynamic";

export default function InvestmentPage() {
  return <InvestmentClient signIn={!!process.env.COMPOUNDOS_PUBLIC_ORIGIN} />;
}
