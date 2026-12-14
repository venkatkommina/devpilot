"use client";

import Link from "next/link";
import { useState } from "react";
import type { User } from "@/lib/types";

export function SiteHeader({
  user,
  onSignOut,
}: {
  user: User | null;
  onSignOut: () => Promise<void>;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <header className="border-b border-gray-200">
      <div className="mx-auto flex max-w-4xl items-center justify-between gap-3 px-4 py-3">
        <Link href="/" className="font-semibold tracking-tight">
          DevPilot
        </Link>
        {user && (
          <div className="flex min-w-0 items-center gap-3 text-sm">
            {failed && (
              <span role="alert" className="text-red-700">
                Couldn&apos;t sign out. Try again.
              </span>
            )}
            <span className="truncate text-gray-600">{user.login}</span>
            <button
              onClick={() => {
                setFailed(false);
                onSignOut().catch(() => setFailed(true));
              }}
              className="shrink-0 underline"
            >
              Sign out
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
