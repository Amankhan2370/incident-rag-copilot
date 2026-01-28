type Props = {
  value: "dark" | "light";
  onChange: (v: "dark" | "light") => void;
};

export default function DarkModeToggle({ value, onChange }: Props) {
  return (
    <button
      className="btn"
      onClick={() => onChange(value === "dark" ? "light" : "dark")}
      title="Toggle dark mode"
    >
      {value === "dark" ? "Dark" : "Light"}
    </button>
  );
}

