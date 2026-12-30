import { useId } from "react";
import styles from "./relativeRanges.module.css";

type Quartiles = { low: number; median: number; high: number };

export function deviation(value: number, median: number) {
  return ((value - median) / median) * 100;
}

// Use one symmetric scale for the entire card. Rounding the ends outwards
// keeps the widest interval in frame without scaling each row to fill it.
export function relativeLimit(rows: Quartiles[]) {
  let largest = 0;
  for (const { low, median, high } of rows) {
    if (!(0 <= low && low < median && median < high)) return null;
    largest = Math.max(largest, -deviation(low, median), deviation(high, median));
  }
  if (!Number.isFinite(largest) || !largest) return null;
  return largest < 1 ? Math.ceil(largest * 10) / 10 : Math.ceil(largest);
}

const percent = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 3 });

export function signedPercent(n: number) {
  if (n === 0) return "0%";
  return (n < 0 ? "−" : "+") + percent.format(Math.abs(n)) + "%";
}

export function RangeScale({ unit, relative, onChange }: {
  unit: "Dollars" | "Views";
  relative: boolean;
  onChange: (relative: boolean) => void;
}) {
  const group = useId();
  return (
    <div className={styles.rangeSwitch} role="radiogroup" aria-label="Range scale">
      {[unit, "% from median"].map((label, index) => (
        <label key={label}>
          <input type="radio" name={group} checked={relative === (index === 1)}
            onChange={() => onChange(index === 1)} />
          <span>{label}</span>
        </label>
      ))}
    </div>
  );
}
