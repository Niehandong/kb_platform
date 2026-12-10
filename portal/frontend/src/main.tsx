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

// 设备诊断门户：冷灰石板色，深青色为主色；引用编号用琥珀色检修标签（见 styles.css）
export const FONT_FAMILY =
  '"PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", -apple-system, "Segoe UI", sans-serif';

document.body.style.fontFamily = FONT_FAMILY;

const theme = {
  token: {
    colorPrimary: "#0f6e74",
    colorLink: "#0f6e74",
    colorText: "#1b2730",
    colorTextSecondary: "#5b6b77",
    colorBgLayout: "#f4f6f7",
    borderRadius: 8,
    fontFamily: FONT_FAMILY,
  },
  components: {
    Layout: { siderBg: "#1b2730", headerBg: "#ffffff", headerHeight: 56, headerPadding: "0 16px" },
    Menu: { darkItemBg: "#1b2730", darkSubMenuItemBg: "#141e26", darkItemSelectedBg: "#0f6e74" },
    Table: { headerBg: "#f4f6f7" },
  },
};

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={theme} button={{ autoInsertSpace: false }}>
      <AntApp>
        <BrowserRouter>
          <AuthProvider>
            <App />
          </AuthProvider>
        </BrowserRouter>
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
);
