"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { createApi, type Api } from "@/lib/api";
import type { User } from "@/lib/types";
import { SignIn } from "./sign-in";
import { SiteHeader } from "./site-header";

export const ApiContext = createContext<Api | null>(null);

export function useApi(): Api {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi must be used inside Providers");
  return api;
}

export function Providers({ children }: { children: ReactNode }) {
  const [signedOut, setSignedOut] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const api = useMemo(
    () =>
      createApi({
        onSignedOut: () => {
          setUser(null);
          setSignedOut(true);
        },
      }),
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    // only succeeds with sign-in on; being signed out is reported through onSignedOut
    api.me(controller.signal).then(setUser, () => {});
    return () => controller.abort();
  }, [api]);

  async function signOut() {
    await api.signOut();
    setUser(null);
    setSignedOut(true);
  }

  let content: ReactNode;
  if (signedOut) {
    // only set after a request, so this never renders on the server
    const failure = new URLSearchParams(window.location.search).get("auth_error");
    content = <SignIn next={window.location.pathname} failure={failure} />;
  } else {
    content = <ApiContext value={api}>{children}</ApiContext>;
  }
  return (
    <>
      <SiteHeader user={user} onSignOut={signOut} />
      {content}
    </>
  );
}
