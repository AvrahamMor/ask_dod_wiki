import type { Metadata } from "next";
import { Heebo } from "next/font/google";
import "./globals.css";

const heebo = Heebo({
  subsets: ["hebrew", "latin"],
  weight: ["400", "500", "600", "700", "800"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "דוד ויקי Studio · מרכז מעקב וביצועים בלייב",
  description: "דשבורד אנליטיקה וביצועים חי עבור @ask.dod.wiki באינסטגרם, יוטיוב שורטס וטיקטוק",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="he" dir="rtl" className={heebo.className}>
      <body className="min-h-screen bg-[#070b14] text-slate-100 antialiased selection:bg-amber-400/30">
        {children}
      </body>
    </html>
  );
}
