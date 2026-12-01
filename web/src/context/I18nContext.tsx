import { createContext, useContext, useState } from 'react';
import type { ReactNode } from 'react';

// 1. 规定语言只能写 'zh' 或 'en'
type Lang = 'zh' | 'en';

// 2. 规定翻译词条的名字只能写 'hello' 或 'switchLang'
type WordKey = 'hello' | 'switchLang';

// 3. 准备中英文翻译字典
const messages = {
  zh: {
    hello: '你好，世界',
    switchLang: '切换语言',
  },
  en: {
    hello: 'Hello, World',
    switchLang: 'Switch Language',
  },
};

// 4. 定义 Context 盒子里要放的三样东西的类型
interface I18nBox {
  lang: Lang;
  changeLang: (newLang: Lang) => void; // 函数：传入新语言，无返回值
  t: (key: WordKey) => string;         // 函数：传入词条名，返回翻译后的字符串
}

// 5. 创建盒子（默认先放个 null）
const I18nContext = createContext<I18nBox | null>(null);

// 6. 定义 Provider 组件接收的 props 类型
interface ProviderProps {
  children: ReactNode; // children 代表被它包裹在里面的所有子组件
}

export function I18nProvider({ children }: ProviderProps) {
  // 告诉 useState，lang 的类型是 Lang，初始值是 'zh'
  const [lang, setLang] = useState<Lang>('zh');

  const changeLang = (newLang: Lang) => {
    setLang(newLang);
  };

  const t = (key: WordKey) => {
    return messages[lang][key];
  };

  return (
    <I18nContext.Provider value={{ lang, changeLang, t }}>
      {children}
    </I18nContext.Provider>
  );
}

// 7. 封装一个拿数据的方法
export function useI18n() {
  const box = useContext(I18nContext);
  // 如果忘记用 <I18nProvider> 包裹组件，就报错提示自己
  if (!box) {
    throw new Error('useI18n 必须在 I18nProvider 内部使用！');
  }
  return box;
}