import tailwindcssAnimate from "tailwindcss-animate";

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        primary: { DEFAULT: "#C8102E", light: "#D6453E", dark: "#A50D24" },
        ink: { 900: "#1A0A0A", 800: "#3D1F1F", 700: "#6B4A47", 600: "#9B8580" },
        ok: "#3FA66A",
        warn: "#FFB300",
        err: "#B5483A",
      },
      fontFamily: {
        sans: [
          "PingFang SC",
          "Microsoft YaHei",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "sans-serif",
        ],
        heading: ["Noto Serif SC", "Songti SC", "SimSun", "serif"],
      },
      boxShadow: {
        glow: "0 0 24px rgba(200,16,46,0.18)",
      },
      keyframes: {
        breathe: {
          "0%,100%": { opacity: "1" },
          "50%": { opacity: "0.35" },
        },
        "fade-up": {
          "0%": { opacity: "0", transform: "translateY(8px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
      },
      animation: {
        breathe: "breathe 1.8s ease-in-out infinite",
        "fade-up": "fade-up 0.35s ease-out",
      },
    },
  },
  plugins: [tailwindcssAnimate],
};
