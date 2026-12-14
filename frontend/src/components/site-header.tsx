"use client";

import Link from "next/link";
import { useState } from "react";
import type { User } from "@/lib/types";
import { ThemeToggle } from "./theme-toggle";

export function SiteHeader({
  user,
  onSignOut,
}: {
  user: User | null;
  onSignOut: () => Promise<void>;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <header className="border-b border-line pt-[env(safe-area-inset-top)]">
      <div className="gutter mx-auto flex max-w-3xl items-center justify-between gap-3 py-1.5">
        <Link href="/" className="inline-flex min-h-11 shrink-0 items-center font-semibold tracking-tight">
          DevPilot
        </Link>
        <div className="flex min-w-0 items-center gap-1 text-sm sm:gap-2">
          {user && <span className="truncate text-muted">{user.login}</span>}
          <ThemeToggle />
          {user && (
            <button
              onClick={() => {
                setFailed(false);
                onSignOut().catch(() => setFailed(true));
              }}
              className="text-action shrink-0 whitespace-nowrap"
            >
              Sign out
            </button>
          )}
        </div>
      </div>
      {failed && user && (
        <p role="alert" className="gutter mx-auto max-w-3xl pb-2 text-right text-sm text-bad">
          Couldn&apos;t sign out. Try again.
        </p>
      )}
    </header>
  );
}
