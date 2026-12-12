import json
import os
import re
import time
from decimal import Decimal as D
from pathlib import Path
from eth_account import Account
from eth_abi import encode, decode
from eth_utils import keccak, to_checksum_address
from bsc_rpc import rpc, rpc_request

W = os.environ.get("PERPBNB_WALLET_ADDRESS", "").lower()

def validate_wallet():
    if not re.fullmatch(r"0x[0-9a-f]{40}", W) or int(W, 16) == 0:
        raise RuntimeError("Set PERPBNB_WALLET_ADDRESS to a valid nonzero BNB Chain address")
U='0x55d398326f99059ff775485246999027b3197955'
B='0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c'
P='0x10ed43c718714eb63d5aa57b78b54704e256024e'
K='0x298e94d5494e7c461a05903dcf41910e0125d019'
V='0x078e31821c94e5a99a64fdc60ccae97e807ffCda'
O='0x0567f2323251f0aab15c8dfb1967e4e8a7d42aee'
M='0x8995edcfb225ffea58bf4c0e24272eeb89bc9533'
SIZE=10**8
WEI=10**18
PRODUCT=5
def calldata(sig,types=(),args=()):
    return '0x'+(keccak(text=sig)[:4]+encode(types,args)).hex()

def tx(to,sig,types=(),args=(),value=0):
    return {'from':W,'to':to,'data':calldata(sig,types,args),'value':hex(value)}

def rawcall(item):
    response=rpc_request({'jsonrpc':'2.0','id':1,'method':'eth_call','params':[item,'latest']})
    if 'error' in response:
        raise RuntimeError(response['error']['message'].split(': 0x')[0])
    return bytes.fromhex(response['result'][2:])

def read(to,sig,outs,types=(),args=()):
    return decode(outs,rawcall(tx(to,sig,types,args)))

def usdt():
    return read(U,'balanceOf(address)',['uint256'],['address'],[W])[0]

def bnb():
    return int(rpc('eth_getBalance',W,'latest'),16)

def position(ids=(5,)):
    r=rawcall(tx(V,'getPositions(address,uint256[])',['address','uint256[]'],[W,list(ids)]))
    words=[int.from_bytes(r[i:i+32],'big') for i in range(0,len(r),32)]
    if len(words)<2 or words[0]!=32:
        raise RuntimeError('Unexpected position response.')
    count=words[1]
    if not count:
        return []
    n=(len(words)-2)//count
    if n not in (9,10) or len(words)!=2+n*count:
        raise RuntimeError('Unexpected position field count.')
    result=[]
    for i in range(count):
        a=words[2+i*n:2+(i+1)*n]
        if a[4]:
            if a[0] not in ids or a[5]!=int(W,16) or a[7] not in (0,1):
                raise RuntimeError('Unexpected position data.')
            result.append({'product':a[0],'leverage':a[1],'price':a[2],'margin':a[4],'long':bool(a[7])})
    return result

def estimate(item, max_gas):
    sim=rpc_request({'jsonrpc':'2.0','id':1,'method':'eth_estimateGas','params':[item,'latest']})
    if 'error' in sim:
        raise RuntimeError(sim['error']['message'].split(': 0x')[0])
    g=int(sim['result'],16)*120//100+1000
    gas_price=int(rpc('eth_gasPrice'),16)
    if g>max_gas or gas_price>10**9:
        raise RuntimeError('Unexpected gas quote.')
    return g,gas_price

def fee():
    return read(K,'minExecutionFee()',['uint256'])[0]

def request_index(direction):
    return read(K,direction+'PositionsIndex(address)',['uint256'],['address'],[W])[0]

def request_active(direction,index):
    name='get'+direction.title()+'PositionRequest(address,uint256)'
    data=rawcall(tx(K,name,['address','uint256'],[W,index]))
    words=[int.from_bytes(data[i:i+32],'big') for i in range(0,len(data),32)]
    return int(W,16) in words[:2]

