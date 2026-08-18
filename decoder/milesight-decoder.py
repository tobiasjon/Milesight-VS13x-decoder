import requests
from requests.auth import HTTPBasicAuth
import logging
import paho.mqtt.client as mqtt
import ssl
import time
import json
from datetime import datetime

import os
from dotenv import load_dotenv
import logging
import signal
import sys
import threading

#Milesight decoder
__version__ = "0.2.0"


#Only read local .env file for debug. remove when done and use OS environtment inside docker
load_dotenv()

class Config:
    IOTOPEN_MQTT_HOST = os.getenv("IOTOPEN_MQTT_HOST", "")
    IOTOPEN_MQTT_PORT = int(os.getenv("IOTOPEN_MQTT_PORT", 8883))
    IOTOPEN_MQTT_USERNAME = os.getenv("IOTOPEN_MQTT_USERNAME")
    IOTOPEN_MQTT_PASSWORD = os.getenv("IOTOPEN_MQTT_PASSWORD")
    IOTOPEN_INSTALLATION_ID = int(os.getenv("IOTOPEN_INSTALLATION_ID",0))
    IOTOPEN_CLIENT_ID = int(os.getenv("IOTOPEN_CLIENT_ID",0))
    IOTOPEN_BASEURL = os.getenv("IOTOPEN_BASEURL")
    IOTOPEN_MQTT_CLIENT_NAME = os.getenv("IOTOPEN_MQTT_CLIENT_NAME", "milesightdecoder")

  

def heartbeat():
    while True:
        logger.info(f"Heartbeat: {sys.argv} is running")
        time.sleep(300)

def handle_signal(sig, frame):
    logger.info("Shutdown signal received")
    running = False
    sys.exit(0)


def on_connect_iot(client, userdata, flags, reason_code, properties):
    logger.info(f"Connected to IoT-Open: {Config.IOTOPEN_MQTT_HOST} with the user: {Config.IOTOPEN_MQTT_USERNAME}: result code {reason_code}")
    client.subscribe(f"{Config.IOTOPEN_CLIENT_ID}/+", qos=1)

def on_disconnect_iot(client, userdata, reason_code, properties):
    logger.warning(f"Disconnected: {reason_code}")

    for attempt in range(3):
        try:
            client.reconnect()
            logger.info("Reconnected")
            return
        except Exception as e:
            logger.warning(f"Reconnect attempt {attempt+1} failed: {e}")
            time.sleep(2)

    logger.error("Reconnect failed, exiting so container can restart")
    os._exit(1)

def send_values_to_iotopen(client, userdata, msg):
    z2m_values = json.loads(msg.payload.decode())
    logger.info(f'Device updated: {msg.topic}')    
    for z2m_key, z2m_value in z2m_values.items(): 
        logger.debug(f'{z2m_key}={z2m_value}')
        client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/z2m/{msg.topic.split("/")[1]}/{z2m_key}',json.dumps(iot_open_value(z2m_value)))

# find device from cache
def find_device_fromcache(device_mac):
    return device_list.get(device_mac)

def create_device(device_mac):
    device=find_device_fromcache(device_mac)
    if device!=None: 
        print("cache hit")
        return device

    iot_devices = requests.get(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}?mac_address={device_mac}", auth=login).json()
    for iot_device in iot_devices:
        iot_functions = requests.get(f'{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}?device_id={iot_device.get("id")}', auth=login).json()
        device={}
        device['id']=iot_device.get("id")
        device['iotopen_functions'] = iot_functions
        device['iotopen_device'] = iot_device

        device_list[device_mac]=device
        print("not in cache")
        return device

    
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'ethernet',
        "meta": {
            "mac_address": f'{device_mac}'
        }
    }
    result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}", auth=login, data=json.dumps(payload)).json()
    print(f'created: {result}')
    #ersätt med att skapa upp enheten och funktionerna i iot-open
    return None

def update_device_meta(device, metakey, metavalue):
    if device:
        device_id=device.get('id')
        iotopen_device=device.get('iotopen_device')
        if iotopen_device: iotopen_device_meta=iotopen_device.get('meta')
        current_meta=""
        if iotopen_device_meta: 
            current_meta=iotopen_device_meta.get(metakey)
            print(f'current meta: {current_meta}')
        if current_meta!=metavalue:
            payload = {
                "value": metavalue
            }
            result = requests.put(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}/{device_id}/meta/{metakey}?create_missing=true" , auth=login, data=json.dumps(payload)).json()
            print(f'updated: {result}')
            return 1
        else:
            print("meta correct")
            return 0    
    else:
        return 0


def decode_incomming(client, userdata, msg):
    rawdevice = json.loads(msg.payload)
    
    logger.info(f'{rawdevice}')
    device_info=rawdevice.get("device_info", {})
#    device=find_device_fromcache(device_info.get("device_mac"))

    device=create_device(device_info.get("device_mac"))
    changes=0
    #uppdatera metadata
    changes += update_device_meta(device, "name", device_info.get("device_name"))
    changes += update_device_meta(device, "firmware_version", device_info.get("firmware_version"))
    changes += update_device_meta(device, "hardware_version", device_info.get("hardware_version"))
    changes += update_device_meta(device, "ip_address", str(device_info.get("ip_address")))
    changes += update_device_meta(device, "serial_number", str(device_info.get("device_sn")))
    print(f'changes: {changes}')
    print(f"visa device: {device}")
    if changes>0:
        device_list.pop(device_info.get("device_mac"))
        device=create_device(device_info.get("device_mac"))


    #device_exists=iot_create_device(device_info)
    device_id=int(device.get('id'))

    #iot_create_function("heartbeat", device_info, device_id)
    #client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{device_info.get("device_name")}/heartbeat',json.dumps(iot_open_value()))

    if rawdevice.get("line_periodic_data")!=None:
        for line in rawdevice.get("line_periodic_data"):
            logger.debug(f'{line}')

            #iot_create_function_line('in',device_info, line, device_id)
            #iot_create_function_line('out',device_info, line, device_id)
            client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/in',json.dumps(iot_open_value(line.get("in"))))
            client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/out',json.dumps(iot_open_value(line.get("out"))))
            if line.get("children_in")!=None:
            #    iot_create_function_line('children_in',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_in',json.dumps(iot_open_value(line.get("children_in"))))
            if line.get("children_out")!=None:
            #    iot_create_function_line('children_out',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_out',json.dumps(iot_open_value(line.get("children_out"))))
    if rawdevice.get("line_total_data")!=None:
        for line in rawdevice.get("line_total_data"):
            if line.get("in_counted")!=None:
            #    iot_create_function_line('in_counted',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/in_counted',json.dumps(iot_open_value(line.get("in_counted"))))
            if line.get("out_counted")!=None:
            #    iot_create_function_line('out_counted',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/out_counted',json.dumps(iot_open_value(line.get("out_counted"))))           
            if line.get("children_in_counted")!=None:
            #    iot_create_function_line('children_in_counted',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_in_counted',json.dumps(iot_open_value(line.get("children_in_counted"))))
            if line.get("children_out_counted")!=None:
            #    iot_create_function_line('children_out_counted',device_info, line, device_id)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_out_counted',json.dumps(iot_open_value(line.get("children_out_counted"))))           
                

def iot_create_device(device_info):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'ethernet',
        "meta": {
            "name": f'{device_info.get("device_name")}',
            "serial_number": f'{device_info.get("device_sn")}',
            "mac_address": f'{device_info.get("device_mac")}',
            "ip": f'{device_info.get("ip_address")}',
            "firmware_version": f'{device_info.get("firmware_version")}',
            "hardware_version": f'{device_info.get("hardware_version")}'
        }
    }
    #if devicelist[device_info.get('device_mac')]:
    iot_devicexists = requests.get(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}?mac_address={device_info.get('device_mac')}", headers=headers, auth=login,).json()
   
    if iot_devicexists==[]:
        result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}", headers=headers, auth=login, data=json.dumps(payload) )
        return result.json()
    else:
        if iot_devicexists[0]["meta"]["ip"]!=device_info.get("ip_address") or iot_devicexists[0]["meta"]["firmware_version"]!=device_info.get("firmware_version"):
            logger.info(f"{device_info.get('name')} changed, updating IoT-Open")
            result = requests.put(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}/{int(iot_devicexists[0]['id'])}", headers=headers, auth=login, data=json.dumps(payload))
            return result.json()
        return iot_devicexists[0]


def iot_create_function_line2(function_name, device, line):
    topic_read = f'obj/eth/{line.get("line_uuid")}/{function_name}'
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'counter',
        "meta": {
            "name": f'{line.get("line_name")} - {function_name}',
            "topic_read": topic_read,
            "device_id": f'{device.get("id")}',
            "line_uuid": f'{line.get("line_uuid")}' 
        }
    }

    iot_functionexists = requests.get(f'{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}?topic_read={topic_read}', auth=login)

    if iot_functionexists.json()==[]:
        result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}", auth=login, data=json.dumps(payload) ).json()
        return result
    else:
        return iot_functionexists



def iot_create_function_line(function_name, device, line, device_id):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    topic_read = f'obj/eth/{line.get("line_uuid")}/{function_name}'
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'counter',
        "meta": {
            "name": f'{device.get("device_name")}-{line.get("line_name")}-{function_name}',
            "topic_read": topic_read,
            "device_id": f'{device_id}',
            "line_uuid": f'{line.get("line_uuid")}' 
        }
    }

    iot_functionexists = requests.get(f'{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}?topic_read={topic_read}', headers=headers, auth=login)

    if iot_functionexists.json()==[]:
        result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}", headers=headers, auth=login, data=json.dumps(payload) ).json()
        return result
    else:
        return iot_functionexists


def iot_create_function(function_name, device, device_id):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    topic_read = f'obj/eth/{device.get("device_name")}/{function_name}'
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'counter',
        "meta": {
            "name": f'{device.get("device_name")}-{function_name}',
            "topic_read": topic_read,
            "device_id": f'{device_id}'
        }
    }

    iot_functionexists = requests.get(f'{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}?topic_read={topic_read}', headers=headers, auth=login)

    if iot_functionexists.json()==[]:
        result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}", headers=headers, auth=login, data=json.dumps(payload) ).json()
        return result
    else:
        return iot_functionexists

    
def iot_open_value(value, timestamp=None):
    if timestamp is None:
        timestamp = int(time.time())

    if isinstance(value, dict):
        value = value.get("value")

    if value is None:
        return {"timestamp": timestamp, "value": 0, "msg": "null"}

    if isinstance(value, bool):
        return {"timestamp": timestamp, "value": int(value), "msg": str(value)}

    if isinstance(value, str):
        return {"timestamp": timestamp, "value": 0, "msg": value}

    if isinstance(value, (int, float)):
        return {"timestamp": timestamp, "value": value, "msg": ""}

    return {"timestamp": timestamp, "value": 0, "msg": f"unsupported:{type(value).__name__}"}

def main():
    global login, logger, client_iot, running
    global device_list
    device_list={}

    logging.Formatter.converter = time.localtime
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s [%(levelname)s] %(message)s"
    )
    logger = logging.getLogger(__name__)
    logger.info(f'Milesight decoder {__version__} starting')

    running = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    login = HTTPBasicAuth(Config.IOTOPEN_MQTT_USERNAME, Config.IOTOPEN_MQTT_PASSWORD)
    # MQTT IoT-Open
    client_iot = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5, client_id=Config.IOTOPEN_MQTT_CLIENT_NAME)
    client_iot.tls_set(certfile=None,
                keyfile=None,
                cert_reqs=ssl.VERIFY_DEFAULT)


    client_iot.username_pw_set(Config.IOTOPEN_MQTT_USERNAME, Config.IOTOPEN_MQTT_PASSWORD)
    client_iot.reconnect_delay_set(1, 60)
    client_iot.on_connect = on_connect_iot
    client_iot.on_disconnect = on_disconnect_iot
    
    try:
        client_iot.connect(host=Config.IOTOPEN_MQTT_HOST, port=Config.IOTOPEN_MQTT_PORT, clean_start=mqtt.MQTT_CLEAN_START_FIRST_ONLY)
    except Exception as e:
        logger.warning(f"Error connecting to MQTT broker for Iot-Open ({Config.IOTOPEN_MQTT_HOST}:{Config.IOTOPEN_MQTT_PORT}): {e}")
        sys.exit(1)

    client_iot.message_callback_add(f"{Config.IOTOPEN_CLIENT_ID}/+", decode_incomming)

    client_iot.loop_start()

    #Start heartbeat
    threading.Thread(target=heartbeat, daemon=True).start()

    logger.info('Starting loop')
    while True:
        time.sleep(0.1)
 

#Running
main()

