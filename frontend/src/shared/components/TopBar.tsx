interface TopBarProps {
  children?: React.ReactNode;
  onGoHome: () => void;
  onOpenSettings: () => void;
}

export function TopBar({ children, onGoHome, onOpenSettings }: TopBarProps) {
  return (
    <header className="topbar">
      <button
        className="brand"
        id="home-button"
        type="button"
        aria-label="返回书架"
        onClick={onGoHome}
      >
        <span className="brand-mark" aria-hidden="true" />
        <span>书伴</span>
      </button>
      {children && <div id="reader-tools" className="reader-tools">{children}</div>}
      <button
        className="button quiet settings-button"
        id="settings-button"
        type="button"
        onClick={onOpenSettings}
      >
        设置
      </button>
    </header>
  );
}
