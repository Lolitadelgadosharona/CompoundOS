import { safeNext } from "./safe-next";
import SignInClient from "./sign-in-client";

export default async function SignInPage({
  searchParams,
}: Readonly<{ searchParams: Promise<{ next?: string | string[] }> }>) {
  return <SignInClient next={safeNext((await searchParams).next)} />;
}
