#!/usr/bin/env python3
"""NSE Swing Trading App with Yahoo Finance, Technical Indicators, 
Paper Trading Bot, and Live P&L Dashboard"""

import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
from datetime import datetime, timedelta
import ta
import ta.momentum
import ta.trend
import ta.volatility
import warnings

warnings.filterwarnings('ignore')

# Page configuration
st.set_page_config(
    page_title="NSE Swing Trading Tool",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS
st.markdown("""
<style>
    .main {
        padding: 0rem 1rem;
    }
    .stButton>button {
        width: 100%;
        margin-top: 5px;
    }
    .positive {
        color: #26a69a;
        font-weight: bold;
    }
    .negative {
        color: #ef5350;
        font-weight: bold;
    }
    .card {
        background: #ffffff;
        padding: 1rem;
        border-radius: 10px;
        margin: 0.5rem 0;
        box-shadow: 0 2px 4px rgba(0,0,0,0.1);
    }
    h1, h2, h3 {
        color: #1e3a5f;
    }
</style>
""", unsafe_allow_html=True)


@st.cache_data(ttl=300)
def fetch_nse_stock(symbol, period="2y", interval="1d"):
    """Fetch NSE stock data using Yahoo Finance with .NS suffix"""
    try:
        ticker = f"{symbol}.NS"
        data = yf.download(ticker, period=period, interval=interval, progress=False)
        if data.empty:
            # Try without .NS suffix
            data = yf.download(symbol, period=period, interval=interval, progress=False)
        if not data.empty:
            data.columns = ['Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume']
        return data
    except Exception as e:
        st.error(f"Error fetching data for {symbol}: {str(e)}")
        return pd.DataFrame()


@st.cache_data(ttl=300)
def fetch_nse_stocks(symbols, period="1y"):
    """Fetch data for multiple NSE stocks"""
    results = {}
    for symbol in symbols:
        data = fetch_nse_stock(symbol, period=period)
        if not data.empty:
            results[symbol] = data
    return results


def calculate_technical_indicators(df):
    """Calculate technical indicators for stock data"""
    if df.empty or len(df) < 50:
        return df, None, None, None

    df = df.copy()

    # RSI
    df['RSI'] = ta.momentum.rsi(df['Close'], window=14)

    # MACD
    macd = ta.trend.MACD(df['Close'])
    df['MACD'] = macd.macd()
    df['MACD_Signal'] = macd.macd_signal()
    df['MACD_Hist'] = macd.macd_historgram()

    # Moving Averages
    df['MA_20'] = ta.trend.sma_indicator(df['Close'], window=20)
    df['MA_50'] = ta.trend.sma_indicator(df['Close'], window=50)
    df['MA_200'] = ta.trend.sma_indicator(df['Close'], window=200)

    # Bollinger Bands
    bb = ta.volatility.BollingerBands(df['Close'])
    df['BB_Upper'] = bb.bollinger_hband()
    df['BB_Lower'] = bb.bollinger_lband()
    df['BB_Middle'] = bb.bollinger_mavg()

    # Stochastic
    stoch = ta.momentum.StochasticOscillator(df['High'], df['Low'], df['Close'])
    df['STOCH_K'] = stoch.stoch_signal()
    df['STOCH_D'] = stoch.stoch_signal()

    # Volume SMA
    df['Volume_SMA'] = df['Volume'].rolling(window=20).mean()

    return df


def generate_signals(df):
    """Generate buy/sell signals based on technical indicators"""
    if df is None or 'RSI' not in df.columns:
        return "Hold", 0

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else latest

    signals = []

    # RSI signal
    rsi = latest['RSI']
    if rsi < 30:
        signals.append("RSI Oversold - Potential Buy")
    elif rsi > 70:
        signals.append("RSI Overbought - Potential Sell")

    # MACD signal
    if latest['MACD'] > latest['MACD_Signal'] and prev['MACD'] <= prev['MACD_Signal']:
        signals.append("MACD Bullish Crossover - Buy")
    elif latest['MACD'] < latest['MACD_Signal'] and prev['MACD'] >= prev['MACD_Signal']:
        signals.append("MACD Bearish Crossover - Sell")

    # Moving Average signal
    if latest['Close'] > latest['MA_50'] and prev['Close'] <= prev['MA_50']:
        signals.append("Price above MA 50 - Bullish")
    elif latest['Close'] < latest['MA_50'] and prev['Close'] >= prev['MA_50']:
        signals.append("Price below MA 50 - Bearish")

    # Bollinger Bands signal
    if latest['Close'] <= latest['BB_Lower']:
        signals.append("Price at BB Lower - Potential Rebound")
    elif latest['Close'] >= latest['BB_Upper']:
        signals.append("Price at BB Upper - Potential Pullback")

    # Combined signal
    buy_signals = sum(1 for s in signals if 'Buy' in s or 'Oversold' in s or 'Rebound' in s)
    sell_signals = sum(1 for s in signals if 'Sell' in s or 'Overbought' in s or 'Pullback' in s)

    if buy_signals > sell_signals and buy_signals >= 2:
        return "BUY", buy_signals
    elif sell_signals > buy_signals and sell_signals >= 2:
        return "SELL", sell_signals
    else:
        return "HOLD", 0


def calculate_pnl(entry_price, exit_price, quantity, trade_type="BUY"):
    """Calculate profit and loss for a trade"""
    if trade_type == "BUY":
        cost = entry_price * quantity
        proceeds = exit_price * quantity
        pnl = proceeds - cost
        pnl_pct = (pnl / cost) * 100
    else:  # SELL short
        proceeds = entry_price * quantity
        cost = exit_price * quantity
        pnl = proceeds - cost
        pnl_pct = (pnl / proceeds) * 100

    return pnl, pnl_pct


def create_candlestick_chart(df, title="Price Chart"):
    """Create Plotly candlestick chart"""
    fig = go.Figure(data=go.Candlestick(
        x=df.index,
        open=df['Open'],
        high=df['High'],
        low=df['Low'],
        close=df['Close'],
        name='Market'
    ))

    # Add moving averages
    if 'MA_20' in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df['MA_20'], 
                                  line=dict(color='yellow', width=2), name='MA 20'))
    if 'MA_50' in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df['MA_50'],
                                  line=dict(color='blue', width=2), name='MA 50'))
    if 'MA_200' in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df['MA_200'],
                                  line=dict(color='purple', width=2), name='MA 200'))

    # Add Bollinger Bands
    if 'BB_Upper' in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df['BB_Upper'],
                                  line=dict(color='gray', width=1, dash='dash'), name='BB Upper'))
        fig.add_trace(go.Scatter(x=df.index, y=df['BB_Lower'],
                                  line=dict(color='gray', width=1, dash='dash'), fill='tonexty', 
                                  name='BB Lower'))

    fig.update_layout(
        title=title,
        xaxis_title="Date",
        yaxis_title="Price (₹)",
        template="plotly_white",
        height=500,
        showlegend=True,
        hovermode='x unified'
    )

    return fig


def create_indicator_chart(df, title="Technical Indicators"):
    """Create technical indicators chart"""
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, 
                        subplot_titles=('RSI', 'MACD', 'Volume'),
                        vertical_spacing=0.05)

    # RSI
    fig.add_trace(go.Scatter(x=df.index, y=df['RSI'], 
                              line=dict(color='purple', width=2), name='RSI'), row=1, col=1)
    fig.add_hline(y=70, line_dash="dot", line_color="red", row=1, col=1)
    fig.add_hline(y=30, line_dash="dot", line_color="green", row=1, col=1)
    fig.add_hline(y=50, line_dash="dash", line_color="gray", row=1, col=1)

    # MACD
    fig.add_trace(go.Scatter(x=df.index, y=df['MACD'],
                              line=dict(color='blue', width=2), name='MACD'), row=2, col=1)
    fig.add_trace(go.Scatter(x=df.index, y=df['MACD_Signal'],
                              line=dict(color='red', width=2), name='Signal'), row=2, col=1)

    # Volume
    fig.add_trace(go.Bar(x=df.index, y=df['Volume'], name='Volume', 
                        marker_color='lightblue'), row=3, col=1)
    fig.add_trace(go.Scatter(x=df.index, y=df['Volume_SMA'],
                              line=dict(color='red', width=1), name='Volume SMA'), row=3, col=1)

    fig.update_height(400)
    fig.update_layout(template="plotly_white", showlegend=True)

    return fig


def main():
    """Main application function"""
    st.title("🇮🇳 NSE Swing Trading Tool")
    st.subheader("Screen & Analyze Stocks with Technical Indicators & Paper Trading")

    # Sidebar
    st.sidebar.header("🔧 Settings")
    
    # Stock selection
    st.sidebar.markdown("### Stock Screener")
    selected_stock = st.sidebar.text_input(
        "Enter NSE Symbol (e.g., RELIANCE, TCS, INFY)",
        placeholder="e.g., RELIANCE"
    ).upper()

    # Time period
    period = st.sidebar.selectbox(
        "Time Period",
        ["1mo", "3mo", "6mo", "1y", "2y"],
        index=3
    )

    # Technical indicators
    st.sidebar.markdown("### Technical Indicators")
    show_rsi = st.sidebar.checkbox("RSI", value=True)
    show_macd = st.sidebar.checkbox("MACD", value=True)
    show_ma = st.sidebar.checkbox("Moving Averages", value=True)
    show_bb = st.sidebar.checkbox("Bollinger Bands", value=True)

    # Paper trading settings
    st.sidebar.markdown("### 📊 Paper Trading")
    initial_capital = st.sidebar.number_input(
        "Initial Capital (₹)",
        min_value=1000,
        value=100000,
        step=1000
    )

    # Initialize session state for paper trading
    if 'paper_trading' not in st.session_state:
        st.session_state.paper_trading = {
            'capital': initial_capital,
            'positions': [],
            'trades': [],
            'start_capital': initial_capital,
            'total_pnl': 0,
            'total_trades': 0,
            'winning_trades': 0,
            'losing_trades': 0
        }

    pt = st.session_state.paper_trading

    # Main area
    col1, col2 = st.columns([2, 1])

    with col1:
        if selected_stock:
            with st.spinner(f"Fetching data for {selected_stock}..."):
                df = fetch_nse_stock(selected_stock, period=period)

            if not df.empty:
                # Calculate indicators
                df = calculate_technical_indicators(df)

                # Generate signals
                signal, strength = generate_signals(df)

                # Display current price info
                latest_close = df['Close'].iloc[-1]
                prev_close = df['Close'].iloc[-2] if len(df) > 1 else latest_close
                price_change = latest_close - prev_close
                price_change_pct = (price_change / prev_close) * 100

                with col2:
                    st.markdown("### 📈 Stock Overview")
                    st.metric("Current Price", f"₹{latest_close:.2f}")
                    st.metric("Daily Change", f"{price_change:.2f} ({price_change_pct:.2f}%)")

                    # Signal display
                    if signal == "BUY":
                        st.success(f"🟢 SIGNAL: {signal} (Strength: {strength}/5)")
                    elif signal == "SELL":
                        st.error(f"🔴 SIGNAL: {signal} (Strength: {strength}/5)")
                    else:
                        st.info(f"🟡 SIGNAL: {signal}")

                # Charts
                st.markdown("### 📊 Price Chart")
                fig = create_candlestick_chart(df, f"{selected_stock} Price Chart")
                st.plotly_chart(fig, use_container_width=True)

                if show_rsi or show_macd or show_ma or show_bb:
                    st.markdown("### 📊 Technical Indicators")
                    ind_fig = create_indicator_chart(df)
                    st.plotly_chart(ind_fig, use_container_width=True)

                # Key levels
                st.markdown("### 📍 Key Levels")
                col_a, col_b, col_c = st.columns(3)
                with col_a:
                    st.info(f"RSI: {df['RSI'].iloc[-1]:.1f}")
                    if df['RSI'].iloc[-1] < 30:
                        st.caption("Oversold")
                    elif df['RSI'].iloc[-1] > 70:
                        st.caption("Overbought")

                with col_b:
                    st.info(f"MACD: {df['MACD'].iloc[-1]:.2f}")
                    st.info(f"Signal: {df['MACD_Signal'].iloc[-1]:.2f}")

                with col_c:
                    st.info(f"MA 20: {df['MA_20'].iloc[-1]:.2f}")
                    st.info(f"MA 50: {df['MA_50'].iloc[-1]:.2f}")

                # Support & Resistance
                high_52w = df['High'].max()
                low_52w = df['Low'].min()
                st.caption(f"52-Week High: ₹{high_52w:.2f} | 52-Week Low: ₹{low_52w:.2f}")

            else:
                st.error(f"No data found for symbol: {selected_stock}")
                st.info("Please check the symbol and try again. NSE symbols should use .NS suffix (e.g., RELIANCE.NS)")

        else:
            st.info("👈 Enter an NSE stock symbol in the sidebar to get started")

    with col2:
        st.markdown("### 💰 Paper Trading Dashboard")

        if selected_stock and not df.empty:
            st.markdown("#### Current Position")
            
            # Position input
            col_p1, col_p2 = st.columns(2)
            with col_p1:
                trade_type = st.radio("Trade Type", ["BUY", "SELL"], horizontal=True)
            with col_p2:
                trade_qty = st.number_input("Quantity", min_value=1, value=10)

            # Current price for reference
            if not df.empty:
                current_price = df['Close'].iloc[-1]
                st.caption(f"Current Price: ₹{current_price:.2f}")

            # Execute trade
            if st.button("Execute Trade", type="primary"):
                if trade_qty > 0 and selected_stock:
                    entry_price = current_price if current_price > 0 else 1
                    pnl, pnl_pct = calculate_pnl(entry_price, entry_price, trade_qty, trade_type)

                    # Add to positions
                    position = {
                        'id': len(pt['positions']) + 1,
                        'symbol': selected_stock,
                        'type': trade_type,
                        'quantity': trade_qty,
                        'entry_price': entry_price,
                        'entry_time': datetime.now(),
                        'current_price': entry_price,
                        'pnl': 0,
                        'pnl_pct': 0
                    }

                    pt['positions'].append(position)

                    # Record trade
                    trade = {
                        'id': len(pt['trades']) + 1,
                        'symbol': selected_stock,
                        'type': trade_type,
                        'quantity': trade_qty,
                        'entry_price': entry_price,
                        'entry_date': datetime.now().strftime("%Y-%m-%d %H:%M"),
                        'exit_price': entry_price,
                        'exit_date': "",
                        'pnl': 0,
                        'pnl_pct': 0
                    }
                    pt['trades'].append(trade)

                    st.success(f"✅ {trade_type} order executed for {trade_qty} shares of {selected_stock}")
                    st.rerun()

            # Open positions
            if pt['positions']:
                st.markdown("#### Open Positions")
                for pos in pt['positions']:
                    if pos['current_price'] > 0:
                        pnl, pnl_pct = calculate_pnl(
                            pos['entry_price'], 
                            pos['current_price'], 
                            pos['quantity'], 
                            pos['type']
                        )
                        if pos['type'] == "BUY":
                            color = "normal" if pnl >= 0 else "inverse"
                        else:
                            color = "normal" if pnl <= 0 else "inverse"

                        with st.expander(f"📈 {pos['symbol']} - {pos['type']} {pos['quantity']} shares"):
                            st.caption(f"Entry: ₹{pos['entry_price']:.2f} | Current: ₹{pos['current_price']:.2f}")
                            st.caption(f"P&L: {pnl_pct:.2f}% (₹{pnl:.2f})")
                            
                            # Update button
                            if st.button(f"Update Price", key=f"update_{pos['id']}"):
                                # Fetch updated price
                                df_new = fetch_nse_stock(pos['symbol'])
                                if not df_new.empty:
                                    pos['current_price'] = df_new['Close'].iloc[-1]
                                    pnl, pnl_pct = calculate_pnl(
                                        pos['entry_price'], 
                                        pos['current_price'], 
                                        pos['quantity'], 
                                        pos['type']
                                    )
                                    st.rerun()

            # Closed trades summary
            closed_trades = [t for t in pt['trades'] if t['exit_date']]
            if closed_trades:
                st.markdown("#### 📋 Trade History")
                df_trades = pd.DataFrame(closed_trades)
                st.dataframe(df_trades[['id', 'symbol', 'type', 'quantity', 'entry_price', 'exit_price', 'pnl', 'pnl_pct']], 
                            column_config={
                                "pnl": st.column_config.NumberColumn(format="₹%.2f"),
                                "pnl_pct": st.column_config.NumberColumn(format="%.2f%%")
                            },
                            hide_index=True,
                            use_container_width=True)

                # Summary stats
                total_trades = len(closed_trades)
                winning = len([t for t in closed_trades if t['pnl'] > 0])
                losing = len([t for t in closed_trades if t['pnl'] < 0])
                avg_pnl = sum(t['pnl'] for t in closed_trades) / total_trades if total_trades > 0 else 0

                st.markdown("#### 📊 Summary")
                st.metric("Total Trades", total_trades)
                st.metric("Winning Trades", winning)
                st.metric("Losing Trades", losing)
                st.metric("Win Rate", f"{(winning/total_trades)*100:.1f}%" if total_trades > 0 else "0%")
                st.metric("Average P&L", f"₹{avg_pnl:.2f}")
        else:
            st.markdown("#### Paper Trading Setup")
            st.info("Select a stock and execute trades to track performance")
            st.metric("Current Capital", f"₹{pt['capital']:.2f}")
            st.metric("Total P&L", f"₹{pt['total_pnl']:.2f}")

        # Auto-pick feature
        st.markdown("### 🤖 Auto Pick")
        st.caption("Auto-select stocks based on screening criteria")
        if st.button("Auto-Select Top Pick"):
            # Simple auto-pick logic: find stocks with RSI < 35 or > 65
            if selected_stock and not df.empty:
                rsi = df['RSI'].iloc[-1]
                if rsi < 35:
                    st.success(f"🟢 Auto-pick: {selected_stock} - RSI {rsi:.1f} (Oversold potential)")
                elif rsi > 65:
                    st.warning(f"🔴 Auto-pick: {selected_stock} - RSI {rsi:.1f} (Overbought potential)")
                else:
                    st.info(f"ℹ️ {selected_stock} - RSI {rsi:.1f} (No clear signal)")
            else:
                st.info("Enter a stock symbol to enable auto-pick")

    # Footer
    st.markdown("---")
    st.markdown("""
    <div style='text-align: center; color: #666; font-size: 0.8rem;'>
        NSE Swing Trading Tool | Data: Yahoo Finance | 
        Paper Trading Simulated | Not Financial Advice
    </div>
    """, unsafe_allow_html=True)


if __name__ == "__main__":
    main()