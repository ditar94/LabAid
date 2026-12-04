/**
 * The app's one date field, so every form shows dates as MM/DD/YYYY and stores them as
 * YYYY-MM-DD the way the API expects.
 */

import ReactDatePicker from "react-datepicker";
import "react-datepicker/dist/react-datepicker.css";

interface Props {
  value: string; // "YYYY-MM-DD" or ""
  onChange: (value: string) => void;
  placeholderText?: string;
  required?: boolean;
  disabled?: boolean;
}

/** Thin wrapper around react-datepicker that works with YYYY-MM-DD strings. */
export default function DatePicker({ value, onChange, placeholderText, required, disabled }: Props) {
  const parsed = value ? new Date(value + "T00:00:00") : null;
  const selected = parsed && !isNaN(parsed.getTime()) ? parsed : null;

  const handleChange = (date: Date | null) => {
    if (!date || isNaN(date.getTime())) {
      onChange("");
      return;
    }
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    onChange(`${y}-${m}-${d}`);
  };

  return (
    <ReactDatePicker
      selected={selected}
      onChange={handleChange}
      dateFormat="MM/dd/yyyy"
      placeholderText={placeholderText || "MM/DD/YYYY"}
      showMonthDropdown
      showYearDropdown
      dropdownMode="select"
      autoComplete="off"
      required={required}
      disabled={disabled}
      portalId="datepicker-portal"
      // Modals focus their first field on open; opening the calendar on focus
      // would cover the modal's buttons before the user asked for it.
      preventOpenOnFocus
    />
  );
}
