import StockClient from "./stock-client";

export default async function StockPage({ searchParams }: { searchParams: Promise<{ symbol?: string | string[] }> }) {
  const { symbol } = await searchParams;
  const value = typeof symbol === "string" ? symbol : "";
  // A new symbol starts from an empty page, never from the previous one's figures.
  return <StockClient key={value} symbol={value} />;
}
