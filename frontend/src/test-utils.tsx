import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";
import { ApiContext } from "@/components/providers";
import type { Api } from "@/lib/api";

export const push = vi.fn();
export const params: { id: string } = { id: "id-1" };

export function renderWithApi(ui: ReactElement, api: Partial<Record<keyof Api, unknown>> = {}) {
  return render(<ApiContext value={api as unknown as Api}>{ui}</ApiContext>);
}

export const page = <T,>(items: T[], next_cursor: string | null = null) => ({ items, next_cursor });
