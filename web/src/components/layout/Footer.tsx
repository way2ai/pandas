import "./Footer.css";

const CURRENT_YEAR = new Date().getFullYear();

export default function Footer() {
  return (
    <footer className="footer">
      <span>© {CURRENT_YEAR} way2ai. All rights reserved.</span>
    </footer>
  );
}
