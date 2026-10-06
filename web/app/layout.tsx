import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "JobRadar — radar lowongan kerja Indonesia",
  description:
    "Unggah CV, atur lokasi & radius, lalu temukan lowongan terdekat dari portal Indonesia dengan skor yang bisa Anda telusuri.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="id">
      <body>{children}</body>
    </html>
  );
}
