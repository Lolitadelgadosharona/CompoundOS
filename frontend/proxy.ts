import { NextResponse, type NextRequest } from "next/server";

// On a server, send visitors without a session to the sign-in page. This is only
// for convenience: the API checks every request itself and guards all data.
export function proxy(request: NextRequest) {
  // Set only on a server. Behind the HTTPS proxy, this process cannot see its own domain.
  const origin = process.env.COMPOUNDOS_PUBLIC_ORIGIN;
  if (!origin || request.cookies.has("compoundos_session"))
    return NextResponse.next();
  const target = new URL("/sign-in", origin);
  target.searchParams.set("next", request.nextUrl.pathname);
  return NextResponse.redirect(target);
}

export const config = {
  matcher: ["/((?!api/|_next/|sign-in$|favicon.ico$).*)"],
};
