import yfinance as yf
import pandas as pd
import ta
import ta.momentum
import ta.trend
import ta.volatility

# Fetch NSE data
symbol = 'RELIANCE'
ticker = f'{symbol}.NS'
data = yf.download(ticker, period='3mo', interval='1d', progress=False)
print(f'Data shape: {data.shape}')
if not data.empty:
    # yfinance may not have Adj Close column, rename if needed
    if 'Adj Close' in data.columns:
        data.columns = ['Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume']
    else:
        data.columns = ['Open', 'High', 'Low', 'Close', 'Volume']
    
    # Calculate indicators
    df = data.copy()
    
    # RSI
    df['RSI'] = ta.momentum.rsi(df['Close'], window=14)
    print(f'RSI latest: {df["RSI"].iloc[-1]:.2f}')
    
    # MACD
    macd = ta.trend.MACD(df['Close'])
    df['MACD'] = macd.macd()
    df['MACD_Signal'] = macd.macd_signal()
    df['MACD_Hist'] = macd.macd_diff()
    print(f'MACD latest: {df["MACD"].iloc[-1]:.2f}')
    print(f'MACD Signal latest: {df["MACD_Signal"].iloc[-1]:.2f}')
    
    # Moving Averages
    df['MA_20'] = ta.trend.sma_indicator(df['Close'], window=20)
    df['MA_50'] = ta.trend.sma_indicator(df['Close'], window=50)
    df['MA_200'] = ta.trend.sma_indicator(df['Close'], window=200)
    print(f'MA 20 latest: {df["MA_20"].iloc[-1]:.2f}')
    print(f'MA 50 latest: {df["MA_50"].iloc[-1]:.2f}')
    
    # Bollinger Bands
    bb = ta.volatility.BollingerBands(df['Close'])
    df['BB_Upper'] = bb.bollinger_hband()
    df['BB_Lower'] = bb.bollinger_lband()
    df['BB_Middle'] = bb.bollinger_mavg()
    print(f'BB Upper latest: {df["BB_Upper"].iloc[-1]:.2f}')
    print(f'BB Lower latest: {df["BB_Lower"].iloc[-1]:.2f}')
    
    # Now test generate_signals function from trading_app
    # Copy the function logic
    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else latest
    
    signals = []
    
    # RSI signal
    rsi = latest['RSI']
    if rsi < 30:
        signals.append('RSI Oversold - Potential Buy')
    elif rsi > 70:
        signals.append('RSI Overbought - Potential Sell')
    
    # MACD signal
    if latest['MACD'] > latest['MACD_Signal'] and prev['MACD'] <= prev['MACD_Signal']:
        signals.append('MACD Bullish Crossover - Buy')
    elif latest['MACD'] < latest['MACD_Signal'] and prev['MACD'] >= prev['MACD_Signal']:
        signals.append('MACD Bearish Crossover - Sell')
    
    # Moving Average signal
    if latest['Close'] > latest['MA_50'] and prev['Close'] <= prev['MA_50']:
        signals.append('Price above MA 50 - Bullish')
    elif latest['Close'] < latest['MA_50'] and prev['Close'] >= prev['MA_50']:
        signals.append('Price below MA 50 - Bearish')
    
    # Bollinger Bands signal
    if latest['Close'] <= latest['BB_Lower']:
        signals.append('Price at BB Lower - Potential Rebound')
    elif latest['Close'] >= latest['BB_Upper']:
        signals.append('Price at BB Upper - Potential Pullback')
    
    print(f'\nGenerated signals: {signals}')
    
    # Combined signal
    buy_signals = sum(1 for s in signals if 'Buy' in s or 'Oversold' in s or 'Rebound' in s)
    sell_signals = sum(1 for s in signals if 'Sell' in s or 'Overbought' in s or 'Pullback' in s)
    
    print(f'Buy signals count: {buy_signals}')
    print(f'Sell signals count: {sell_signals}')
    
    if buy_signals > sell_signals and buy_signals >= 2:
        print(f'RESULT: BUY (strength: {buy_signals}/5)')
    elif sell_signals > buy_signals and sell_signals >= 2:
        print(f'RESULT: SELL (strength: {sell_signals}/5)')
    else:
        print(f'RESULT: HOLD')