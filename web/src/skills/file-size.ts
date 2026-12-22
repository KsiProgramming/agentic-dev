import { numberFormat } from "@/lib/locale";

/** A file's size written out (design-language.md): "1 byte", "177 bytes", "4 KB". */
export function fileSize(bytes: number): string {
  if (bytes === 1) return "1 byte";
  const format = numberFormat();
  return bytes < 1024
    ? `${format.format(bytes)} bytes`
    : `${format.format(Math.round(bytes / 1024))} KB`;
}
