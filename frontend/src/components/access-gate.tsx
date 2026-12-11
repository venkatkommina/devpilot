"use client";

import { useState } from "react";

export function AccessGate({
  rejected,
  onSubmit,
}: {
  rejected: boolean;
  onSubmit: (key: string) => void;
}) {
  const [value, setValue] = useState("");
  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold tracking-tight">DevPilot</h1>
      <p className="text-sm text-gray-600">
        This demo is private. Enter the access key you were given to continue. It stays in this tab
        only and is sent to the API with each request.
      </p>
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (value.trim()) onSubmit(value.trim());
        }}
      >
        <label className="flex flex-col gap-1 text-sm font-medium">
          Access key
          <input
            type="password"
            autoComplete="off"
            autoFocus
            value={value}
            onChange={(event) => setValue(event.target.value)}
            className="rounded border border-gray-300 px-3 py-2 font-normal"
          />
        </label>
        {rejected && (
          <p role="alert" className="text-sm text-red-700">
            That key was not accepted. Check it and try again.
          </p>
        )}
        <button
          type="submit"
          disabled={!value.trim()}
          className="rounded bg-gray-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          Continue
        </button>
      </form>
    </main>
  );
}
