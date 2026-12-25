import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

/**
 * Draws all icons from the same house, with the Chrome of this computer: `npm run icons`.
 * The results are in Git, so the build does not need a browser.
 */
const SIGN = `
  <path fill="#dde7e0" d="M24 5 43 20.5V41a2.5 2.5 0 0 1-2.5 2.5h-33A2.5 2.5 0 0 1 5 41V20.5Z"/>
  <path fill="none" stroke="#0d5c49" stroke-width="2.5" stroke-linecap="round" d="M13 33h22M13 33v-4M24 33v-4M35 33v-4"/>
  <path fill="#c97a12" d="m29.5 25.5-3.8-6.6h7.6Z"/>`;

/** `sign`: how much of the icon the house takes. `radius`: the corners, of 48. */
function icon(sign: number, radius: number): string {
  const margin = (48 / sign - 48) / 2;
  const size = 48 + 2 * margin;
  const corner = (radius / 48) * size;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${-margin} ${-margin} ${size} ${size}">
  <rect x="${-margin}" y="${-margin}" width="${size}" height="${size}" rx="${corner}" fill="#0d5c49"/>${SIGN}
</svg>
`;
}

const folder = new URL("../public/icons/", import.meta.url);
await mkdir(folder, { recursive: true });
const normal = icon(0.8, 10);
await writeFile(new URL("icon.svg", folder), normal);

const files = [
  { name: "icon-192.png", size: 192, svg: normal },
  { name: "icon-512.png", size: 512, svg: normal },
  // The system cuts these two into its own form, so the colour goes to the edge. Of the maskable
  // one, only a circle with 80 % of the width is always visible.
  { name: "maskable-512.png", size: 512, svg: icon(0.625, 0) },
  { name: "apple-touch-icon.png", size: 180, svg: icon(0.75, 0) },
];
const browser = await chromium.launch({ channel: "chrome" });
for (const { name, size, svg } of files) {
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  await page.setContent(`<style>*{margin:0}svg{display:block;width:100vw}</style>${svg}`);
  await page.screenshot({ path: new URL(name, folder).pathname, omitBackground: true });
  await page.close();
}
await browser.close();
