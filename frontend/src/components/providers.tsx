"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { loadAccessKey, saveAccessKey } from "@/lib/access-key";
import { createApi, type Api } from "@/lib/api";
import type { User } from "@/lib/types";
import { AccessGate } from "./access-gate";
import { SignIn } from "./sign-in";
import { SiteHeader } from "./site-header";

export const ApiContext = createContext<Api | null>(null);

export function useApi(): Api {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi must be used inside Providers");
  return api;
}

// The API decides how people get in, and this follows what it answers: a 401 asks for the access
// key or offers GitHub sign-in, so one build works with both.
type Gate = { kind: "key"; hadKey: boolean } | { kind: "sign-in" };

export function Providers({ children }: { children: ReactNode }) {
  const [gate, setGate] = useState<Gate | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [epoch, setEpoch] = useState(0);
  const api = useMemo(
    () =>
      createApi({
        getKey: loadAccessKey,
        onInvalidKey: () => setGate({ kind: "key", hadKey: loadAccessKey() !== null }),
        onSignedOut: () => {
          setUser(null);
          setGate({ kind: "sign-in" });
        },
      }),
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    // only succeeds with sign-in on; being signed out is reported through onSignedOut
    api.me(controller.signal).then(setUser, () => {});
    return () => controller.abort();
  }, [api, epoch]);

  async function signOut() {
    await api.signOut();
    setUser(null);
    setGate({ kind: "sign-in" });
  }

  let content: ReactNode;
  if (gate?.kind === "key") {
    content = (
      <AccessGate
        rejected={gate.hadKey}
        onSubmit={(key) => {
          saveAccessKey(key);
          setGate(null);
          setEpoch((value) => value + 1);
        }}
      />
    );
  } else if (gate?.kind === "sign-in") {
    // gates only appear after a request, so this never renders on the server
    const failure = new URLSearchParams(window.location.search).get("auth_error");
    content = <SignIn next={window.location.pathname} failure={failure} />;
  } else {
    content = (
      <ApiContext value={api}>
        <div key={epoch} className="flex flex-1 flex-col">
          {children}
        </div>
      </ApiContext>
    );
  }
  return (
    <>
      <SiteHeader user={user} onSignOut={signOut} />
      {content}
    </>
  );
}
