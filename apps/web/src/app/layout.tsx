import type { Metadata, Viewport } from "next";
import "@fontsource-variable/anek-devanagari/wght.css";
import "@fontsource-variable/anek-latin/wght.css";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Samvadah: spoken interview practice", template: "%s | Samvadah" },
  description: "Practise job interviews by voice, with questions that adapt to your answers.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f6f7f9" },
    { media: "(prefers-color-scheme: dark)", color: "#0f1524" },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body className="font-sans antialiased">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-10 focus:rounded focus:bg-surface focus:px-4 focus:py-2"
        >
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
