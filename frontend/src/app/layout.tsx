import type { Metadata, Viewport } from "next";
import { Providers } from "@/components/providers";
import { ThemeScript } from "@/components/theme-script";
import "./globals.css";

export const metadata: Metadata = {
  title: "DevPilot",
  description: "Evidence-backed answers about software repositories.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  // needed for the safe-area insets to be non-zero
  viewportFit: "cover",
  // Android: shrink the page above the on-screen keyboard instead of covering it
  interactiveWidget: "resizes-content",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" data-theme="dark" className="antialiased" suppressHydrationWarning>
      <head>
        <ThemeScript />
      </head>
      <body className="flex min-h-dvh flex-col bg-canvas font-sans text-ink">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
