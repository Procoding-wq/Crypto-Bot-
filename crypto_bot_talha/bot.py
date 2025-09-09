import time
from binance.client import Client
from binance.enums import *
import logging
import os
from dotenv import load_dotenv
import math

load_dotenv()

# Initialize logging
logging.basicConfig(level=logging.INFO)

# Binance API credentials
api_key = os.environ.get('api_key')
api_secret = os.environ.get('api_secret')
sandbox_mode = os.environ.get('sandbox_mode', 'False').lower() == 'true'

# Initialize Binance Client
client = Client(api_key, api_secret) 
client.API_URL = "https://testnet.binance.vision/api" \



# Parameters
symbol = os.environ.get('symbol')
entry_price = float(os.environ.get('entry_price'))
limit_buy_price = float(os.environ.get('LIMIT_ORDER_BUY_ENTRY_PRICE', '0') or 0)
limit_sell_price = float(os.environ.get('LIMIT_ORDER_SELL_ENTRY_PRICE', '0') or 0)
usd_amount = float(os.environ.get('usdt_amount'))
leverage = int(os.environ.get('leverage'))

# Set leverage
client.futures_change_leverage(symbol=symbol, leverage=leverage)

# Utility: get symbol precision
def get_symbol_precision(symbol):
    info = client.futures_exchange_info()
    for s in info['symbols']:
        if s['symbol'] == symbol:
            for f in s['filters']:
                if f['filterType'] == 'LOT_SIZE':
                    return int(round(-1 * (math.log10(float(f['stepSize'])))))
    return 3

# Get current price
def get_current_price(symbol):
    ticker = client.futures_symbol_ticker(symbol=symbol)
    return float(ticker['price'])

# Check USDT balance
def check_balance():
    balance_info = client.futures_account_balance()
    for asset in balance_info:
        if asset['asset'] == 'USDT':
            # logging.info(f"Available USDT Balance: {asset['balance']}")
            return float(asset['balance'])
    return 0

# Get current position
def get_position(symbol):
    positions = client.futures_position_information(symbol=symbol)
    for pos in positions:
        amt = float(pos['positionAmt'])
        if amt != 0:
            print(f'Opened Position for {symbol} => {pos} ')
            return amt  # positive=long, negative=short
    return 0

# Calculate quantity based on USDT amount and leverage
def calculate_quantity(symbol, usdt_amount):
    price = get_current_price(symbol)
    precision = get_symbol_precision(symbol)
    qty = usdt_amount / price  # Do NOT multiply by leverage
    return round(qty, precision)

# Place market/limit order only if no duplicate open order exists
def place_order(symbol, side, quantity):
    min_qty = 0.001
    if quantity < min_qty:
        logging.warning(f"Quantity {quantity} below min. Skipping order.")
        return None

    # Decide price
    if side == SIDE_BUY:
        price = limit_buy_price
    else:
        price = limit_sell_price

    # Check for existing open orders at same price and side
    open_orders = client.futures_get_open_orders(symbol=symbol)
    for o in open_orders:
        if o["side"] == side and float(o["price"]) == float(price):
            logging.info(f"Duplicate {side} order at price {price} already exists. Skipping new order.")
            return None

    # Place order if not duplicate
    order = client.futures_create_order(
        symbol=symbol,
        side=side,
        type=FUTURE_ORDER_TYPE_STOP,
        stopPrice=entry_price,
        price=price,
        quantity=quantity,
        timeInForce=TIME_IN_FORCE_GTC  # required for LIMIT orders
    )
    logging.info(f"{side} order placed: {order}")

    return order

def place_stop_loss_order(side):
    sl_side = SIDE_SELL if side == SIDE_BUY else SIDE_BUY
    # Decide stop loss price
    if side == SIDE_BUY:
        stop_loss_price = limit_sell_price
    else:
        stop_loss_price = limit_buy_price

    stop_loss_order = client.futures_create_order(
            symbol=symbol,
            side=sl_side,
            type='STOP_MARKET',  # stop-loss should be MARKET execution
            stopPrice=stop_loss_price,
            closePosition=True,  # close whole position
            timeInForce=TIME_IN_FORCE_GTC
        )
    
    return stop_loss_order

# Close existing position
def close_position(symbol):
    amt = get_position(symbol)
    if amt == 0:
        return
    side = SIDE_SELL if amt > 0 else SIDE_BUY
    qty = abs(amt)
    logging.info(f"Closing existing position: {qty} contracts, {side}")
    place_order(symbol, side, qty)
    time.sleep(2)  # wait for Binance to update

# Main trading logic
def trade_loop():
    initial_side = None
    while True:
        try:
            balance = check_balance()
            if balance < (usd_amount / leverage):
                logging.error("Insufficient balance.")
                time.sleep(10)
                continue

            current_price = get_current_price(symbol)
            print(f'{symbol} current price is {current_price} and balance is {balance}')
            position = get_position(symbol)
            print(f'positon => {position}')
            print(f'initial side => {initial_side}')

            # Determine initial trade direction if no open position
            if position == 0 and initial_side is None:
                if entry_price > current_price:
                    initial_side = SIDE_BUY
                    qty = calculate_quantity(symbol, usd_amount)
                    place_order(symbol, initial_side, qty)
                    logging.info(f"Limit buy order placed, waiting to BUY at {entry_price}...")
                elif entry_price < current_price:
                    initial_side = SIDE_SELL
                    qty = calculate_quantity(symbol, usd_amount)
                    place_order(symbol, initial_side, qty)
                    logging.info(f"Limit sell order placed, Waiting to SELL at {entry_price}...")

            # Check if we should place the initial order
            if initial_side and position == 0:
                if (initial_side == SIDE_BUY and current_price >= entry_price) or \
                   (initial_side == SIDE_SELL and current_price <= entry_price):
                    # qty = calculate_quantity(symbol, usd_amount)
                    logging.info(f"Price reached {entry_price}")
                    # place_order(symbol, initial_side, qty)

            # Monitor for reversal
            if position != 0:
                # amt = position
                # side = SIDE_BUY if amt > 0 else SIDE_SELL
                if (initial_side == SIDE_BUY and current_price < entry_price) or \
                   (initial_side == SIDE_SELL and current_price > entry_price):
                    logging.info(f"Price ${current_price} crossed entry price ${entry_price} Placing stop loss order.")
                    place_stop_loss_order(initial_side)
                    new_side = SIDE_SELL if initial_side == SIDE_BUY else SIDE_BUY
                    logging.info(f"Placing ${new_side} order.")
                    qty = calculate_quantity(symbol, usd_amount)
                    place_order(symbol, new_side, qty)
                    initial_side = new_side  # update initial side status

            time.sleep(1)

        except Exception as e:
            logging.error(f"Error in trade loop: {e}")
            time.sleep(5)

# Run
if __name__ == "__main__":
    trade_loop()