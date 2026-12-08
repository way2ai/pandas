# pandas

This is a Agent SAAS platform.

The Project help enhance to learn python/react/agent.

## structure

~~~text
web/src/
├── assets/                   # 静态资源（图片、SVG、字体）
│   └── react.svg ...
├── components/               # 全站可复用的通用 UI 组件
│   └── layout/               # 布局类公共组件（替代原来的 common/）
│       ├── Header.tsx
│       ├── Header.css
│       ├── Footer.tsx
│       └── Footer.css
├── pages/                    # 路由级页面（每个页面独立文件夹，就近放样式和专属子组件）
│   ├── home/
│   │   └── HomePage.tsx      # 原 Home.tsx -> 统一加 Page 后缀
│   ├── login/
│   │   ├── LoginPage.tsx     # 原 Login.tsx -> 统一加 Page 后缀
│   │   └── LoginPage.css
│   └── agent/
│       ├── AgentPage.tsx
│       ├── AgentPage.css
│       ├── AgentItem.tsx     # 只在 Agent 页用的子组件，就近放在这里
│       └── AgentItem.css
├── stores/                   # 全局状态管理（复数命名，替代原来的 store/）
│   └── authStore.ts          # 原 AuthStore.ts -> 非组件 TS 文件用小驼峰
├── services/                 # 网络请求与后端 API 模块
│   └── request.ts            # 原 utils/request.ts 移到这里（以后可加 authApi.ts 等）
├── context/                  # React Context
│   └── I18nContext.tsx
├── types/                    # 跨模块共用的 TypeScript 类型定义（如 user.ts）
├── utils/                    # 纯工具函数（不依赖 React 和接口请求，如格式化、加密）
├── demos/                    # 专门收纳学习练习用的 Demo，不污染正式代码
│   ├── MemoDemo.tsx
│   ├── VirtualListPageDemo.tsx
│   ├── CartStoreDemo.tsx
│   └── ShopPageDemo.tsx
├── App.tsx
├── App.css
├── index.css                 # 全局基础样式、Reset、CSS 变量（Design Tokens）
└── main.tsx
~~~