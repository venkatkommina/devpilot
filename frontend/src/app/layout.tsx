import type { Metadata } from "next";
import Link from "next/link";
import { Providers } from "@/components/providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "DevPilot",
  description: "Evidence-backed answers about software repositories.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col bg-white font-sans text-gray-900">
        <header className="border-b border-gray-200">
          <div className="mx-auto flex max-w-4xl items-center px-4 py-3">
            <Link href="/" className="font-semibold tracking-tight">
              DevPilot
            </Link>
          </div>
        </header>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
