import { useState, useMemo, useCallback, memo} from 'react';

interface ChildProps {
    config: { theme: string };
    onReset: () => void;
}

const ExpensiveChild = memo(({ config, onReset }: ChildProps ) => {
    return (
        <div style={{ backgroundColor: config.theme === 'dark' ? '#333' : '#eee' }}>
            <p>我是很重的子组件</p>
            <button onClick={onReset}>重置父组件计数</button>
        </div>
    );
});

export default function MemoDemo() {
    const [count, setCount] = useState(0);
    const [text, setText] = useState('');

    // useMemo 锁住对象
    const childConfig = useMemo(() => {
        return { theme: 'dark' };
    }, []);

    // useCallback 锁住函数
    const handleReset = useCallback(() => {
        setCount(0);
    }, []);

    // useMemo 用法2：缓存耗时计算结果
    const doubleCount = useMemo(() => {
        console.log('计算 doubleCount');
        return count * 2;
    }, [count]);

    return (
        <>
            <input value={text} onChange={e => setText(e.target.value)} placeholder='随便打字测试'></input>
            <button onClick={() => setCount((c) => c + 1)}>Count: {count} Double: {doubleCount}</button>
            <ExpensiveChild config={childConfig} onReset={handleReset} />
        </>
    )
}