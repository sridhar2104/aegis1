import "./globals.css";
import type { ReactNode } from "react";
import { Atkinson_Hyperlegible, B612 } from "next/font/google";
import { THEME_BOOT } from "@/components/ThemeToggle";

// B612: the typeface Airbus designed for cockpit displays (numbers, codes, clock).
// Atkinson Hyperlegible: interface text, designed for legibility.
const display = B612({ subsets: ["latin"], weight: ["400", "700"], variable: "--nf-b612", display: "swap" });
const body = Atkinson_Hyperlegible({ subsets: ["latin"], weight: ["400", "700"], variable: "--nf-atkinson", display: "swap" });

export const metadata = {
  title: "AEGIS Operations Control",
  description: "Detect disruptions, decide the recovery, and keep every traveller informed",
};
export const viewport = { themeColor: "#0d1625" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" data-theme="dark" className={`${display.variable} ${body.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} />
      </head>
      <body className="min-h-screen">
        <a href="#main" className="skip-link btn btn-primary">Skip to main content</a>
        {children}
      </body>
    </html>
  );
}
