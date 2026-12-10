import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import dayjs from "dayjs";
import "dayjs/locale/zh-cn";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { AuthProvider } from "./auth";
import "./styles.css";

dayjs.locale("zh-cn");

// Ant Design Pro 的默认观感：拂晓蓝主色、深色侧边栏、浅灰底
const theme = {
  token: {
    colorPrimary: "#1677ff",
    colorBgLayout: "#f5f7fa",
    borderRadius: 6,
    fontFamily:
      '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Helvetica Neue", Arial, sans-serif',
  },
  components: {
    Layout: {
      siderBg: "#001529",
      headerBg: "#ffffff",
      headerHeight: 56,
      headerPadding: "0 16px",
      footerBg: "transparent",
    },
    Menu: { darkItemBg: "#001529", darkSubMenuItemBg: "#000c17" },
    Table: { headerBg: "#fafafa" },
    Card: { headerFontSize: 15 },
  },
};

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={theme}>
      <AntApp>
        <BrowserRouter basename="/auth">
          <AuthProvider>
            <App />
          </AuthProvider>
        </BrowserRouter>
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
);
