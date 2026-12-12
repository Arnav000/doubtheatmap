"use client";

import { QRCodeSVG } from "qrcode.react";

/** QR code that opens the join page with the code already filled in. */
export function JoinQr({ url }: { url: string }) {
  return (
    <QRCodeSVG
      value={url}
      size={132}
      level="M"
      marginSize={2}
      fgColor="#1d2321"
      title="Scan to join this lecture"
    />
  );
}
