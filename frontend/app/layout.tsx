import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SLC Document Tools",
  description: "Document formatting, linked image retrieval and Word/PDF utilities for South London College.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: `
          try {
            const theme = localStorage.getItem("slc-theme");
            if (theme === "light" || theme === "dark") {
              document.documentElement.dataset.theme = theme;
            }
          } catch {}
        ` }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
