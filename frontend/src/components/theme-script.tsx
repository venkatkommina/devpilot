"use client";

import { themeScript } from "@/lib/theme";

// The browser runs it from the server HTML. React doesn't run scripts it renders itself and
// warns about them, hence the other type on the client (Next's "preventing flash" guide).
export function ThemeScript() {
  return (
    <script
      type={typeof window === "undefined" ? "text/javascript" : "text/plain"}
      suppressHydrationWarning
      dangerouslySetInnerHTML={{ __html: themeScript }}
    />
  );
}
