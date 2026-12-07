import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { AppChrome } from "@/components/signal/AppChrome";
import { ThemeProvider } from "@/components/signal/ThemeProvider";
import { PipelineRunProvider } from "@/components/signal/PipelineRunProvider";
import { TopNav } from "@/components/signal/TopNav";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "OpenRole",
  description: "Find roles, track your pipeline, draft outreach.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full`} suppressHydrationWarning>
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var t=localStorage.getItem("openrole_theme");if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"}if(t==="dark")document.documentElement.classList.add("dark")}catch(e){}})();`,
          }}
        />
      </head>
      <body className="min-h-full font-sans antialiased text-slate-900 dark:text-slate-100">
        <ThemeProvider>
          <PipelineRunProvider>
            <TopNav />
            <AppChrome>{children}</AppChrome>
          </PipelineRunProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
