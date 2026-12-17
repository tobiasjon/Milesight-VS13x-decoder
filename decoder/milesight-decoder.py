import requests
from requests.auth import HTTPBasicAuth
import logging
import paho.mqtt.client as mqtt
import ssl
#import time
import json
#from datetime import datetime

import os
from dotenv import load_dotenv
import logging
import signal
import sys
import threading
#from datetime import datetime, time
import time
from datetime import datetime
#Milesight decoder
__version__ = "0.2.4"
running = True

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
    global running
    logger.info(f"Shutdown signal received (signal={sig})")
    running = False
    # Ingen sys.exit() här – låt huvudloopen avsluta kontrollerat

def parse_time(t_str):
    """Parsar 'HH:MM' eller 'HH.MM' till time-objekt."""
    t_str = t_str.replace(".", ":")  # hantera '13.00'
    return datetime.strptime(t_str, "%H:%M").time()

def within_measure_window(start_str, end_str, now=None):
    """Returnerar True om nuvarande tid är inom [start, end]."""
    now = now or datetime.now().time()
    start = parse_time(start_str)
    end = parse_time(end_str)
    
    if start <= end:
        return start <= now <= end
    else:
        # Hanterar intervall över midnatt, t.ex. 23:00 -> 02:00
        return now >= start or now <= end


def on_connect_iot(client, userdata, flags, reason_code, properties):
    logger.info(f"Connected to IoT-Open: {Config.IOTOPEN_MQTT_HOST} with the user: {Config.IOTOPEN_MQTT_USERNAME}: result code {reason_code}")
    client.subscribe(f"{Config.IOTOPEN_CLIENT_ID}/+", qos=1)

def on_disconnect_iot(client, userdata, disconnect_flags, reason_code, properties):
    # Om vi själva initierade en clean disconnect (t.ex. vid SIGTERM),
    # reconnecta inte – låt processen avslutas snyggt.
    if reason_code == 0:
        logger.info("Clean disconnect, not reconnecting")
        return

    # Om broker skickade en DISCONNECT-paket (t.ex. session expired,
    # server shutdown) kan vi fortfarande försöka reconnecta,
    # men logga det tydligt så vi ser skillnad i loggen.
    source = "broker" if disconnect_flags.is_disconnect_packet_from_server else "network/client"
    logger.warning(f"Disconnected from {source}: {reason_code}")

    # Försök reconnecta med backoff. Vi sover lite längre för varje
    # försök så vi inte hamrar på brokern om den är nere.
    delays = [2, 5, 10]
    for attempt, delay in enumerate(delays, start=1):
        try:
            client.reconnect()
            logger.info(f"Reconnected on attempt {attempt}")
            return
        except Exception as e:
            logger.warning(f"Reconnect attempt {attempt} failed: {e}")
            time.sleep(delay)

    logger.error("Reconnect failed after 3 attempts, exiting so container can restart")
    os._exit(1)

# find device from cache
def find_device_fromcache(device_mac):
    return device_list.get(device_mac)

def create_device(device_mac):
    device=find_device_fromcache(device_mac)
    if device!=None: 
        logger.debug("cache hit")
        return device

    iot_devices = requests.get(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}?mac_address={device_mac}", auth=login, timeout=10).json()
    #print(iot_devices)
    for iot_device in iot_devices:
        iot_functions = requests.get(f'{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}?device_id={iot_device.get("id")}', auth=login, timeout=10).json()
        device={}
        device['id']=iot_device.get("id")
        device['iotopen_functions'] = iot_functions
        device['iotopen_device'] = iot_device

        device_list[device_mac]=device
        logger.debug("not in cache")
        return device

    
    payload = {
        "installation_id": Config.IOTOPEN_INSTALLATION_ID,
        "type": 'ethernet',
        "meta": {
            "mac_address": f'{device_mac}'
        }
    }
    result = requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}", auth=login, data=json.dumps(payload), timeout=10).json()
    device={}
    device["id"]=result.get('id')
    device['iotopen_functions']=[]
    device["iotopen_device"]=result
    device_list[device_mac]=device
 
    logger.info(f'created: {device}')
    #ersätt med att skapa upp enheten och funktionerna i iot-open
    return device

def update_device_meta(device, metakey, metavalue):
    if device:
        device_id=device.get('id')
        iotopen_device=device.get('iotopen_device')
        if iotopen_device: iotopen_device_meta=iotopen_device.get('meta')
        current_meta=""
        if iotopen_device_meta: 
            current_meta=iotopen_device_meta.get(metakey)
            #print(f'current meta: {current_meta}')
        if current_meta!=metavalue:
            payload = {
                "value": metavalue
            }
            result = requests.put(f"{Config.IOTOPEN_BASEURL}/api/v2/devicex/{Config.IOTOPEN_INSTALLATION_ID}/{device_id}/meta/{metakey}?create_missing=true" , auth=login, data=json.dumps(payload), timeout=10).json()
            logger.debug(f'updated: {result}')
            return 1
        else:
            logger.debug("meta correct")
            return 0    
    else:
        return 0


def decode_incomming(client, userdata, msg):
    rawdevice = json.loads(msg.payload)
    
    logger.info(f'{rawdevice}')
    device_info=rawdevice.get("device_info", {})

    device=create_device(device_info.get("device_mac"))
    changes=0
    #uppdatera metadata
    changes += update_device_meta(device, "name", device_info.get("device_name"))
    changes += update_device_meta(device, "firmware_version", device_info.get("firmware_version"))
    changes += update_device_meta(device, "hardware_version", device_info.get("hardware_version"))
    changes += update_device_meta(device, "ip_address", str(device_info.get("ip_address")))
    changes += update_device_meta(device, "serial_number", str(device_info.get("device_sn")))
 #   print(f"visa device: {device}")
 
    if device['iotopen_device'].get('meta').get('measure_starttime')!=None and device['iotopen_device'].get('meta').get('measure_endtime')!=None:
        if not within_measure_window(device['iotopen_device'].get('meta').get('measure_starttime'), device['iotopen_device'].get('meta').get('measure_endtime')):
            logger.info("outside measure window, skipping data processing")
            return
        else:
            logger.info("within measure window, processing data")
    else:
        logger.info("measure window not set")

#        print(f" measure_starttime {device['iotopen_device'].get('meta').get('measure_starttime')}")
#        print(f" measure_endtime {device['iotopen_device'].get('meta').get('measure_endtime')}")
    if rawdevice.get("line_periodic_data")!=None:
        for line in rawdevice.get("line_periodic_data"):
            logger.debug(f'{line}')

            changes += iot_create_function_line2('in',device, line)
            changes += iot_create_function_line2('out',device, line)
            client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/in',json.dumps(iot_open_value(line.get("in"))))
            client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/out',json.dumps(iot_open_value(line.get("out"))))
            if line.get("children_in")!=None:
                changes += iot_create_function_line2('children_in',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_in',json.dumps(iot_open_value(line.get("children_in"))))
            if line.get("children_out")!=None:
                changes += iot_create_function_line2('children_out',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_out',json.dumps(iot_open_value(line.get("children_out"))))
    if rawdevice.get("line_total_data")!=None:
        for line in rawdevice.get("line_total_data"):
            if line.get("in_counted")!=None:
                changes += iot_create_function_line2('in_counted',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/in_counted',json.dumps(iot_open_value(line.get("in_counted"))))
            if line.get("out_counted")!=None:
                changes += iot_create_function_line2('out_counted',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/out_counted',json.dumps(iot_open_value(line.get("out_counted"))))           
            if line.get("children_in_counted")!=None:
                changes += iot_create_function_line2('children_in_counted',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_in_counted',json.dumps(iot_open_value(line.get("children_in_counted"))))
            if line.get("children_out_counted")!=None:
                changes += iot_create_function_line2('children_out_counted',device, line)
                client_iot.publish(f'{Config.IOTOPEN_CLIENT_ID}/obj/eth/{line.get("line_uuid")}/children_out_counted',json.dumps(iot_open_value(line.get("children_out_counted"))))           

    # if changed read new version
    if changes>0:
        device_list.pop(device_info.get("device_mac"))
        device=create_device(device_info.get("device_mac"))                



def iot_create_function_line2(function_name, device, line):
    topic_read = f'obj/eth/{line.get("line_uuid")}/{function_name}'
 
    for iotfunction in device.get('iotopen_functions'):
        meta=iotfunction.get("meta")
        if meta.get('topic_read')==topic_read:
            print("found function match")
            return 0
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
    requests.post(f"{Config.IOTOPEN_BASEURL}/api/v2/functionx/{Config.IOTOPEN_INSTALLATION_ID}", auth=login, data=json.dumps(payload), timeout=10 ).json()
    return 1





    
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

    logger.info('Starting loop')
    try:
        while running:
            time.sleep(0.1)
    finally:
        logger.info("Disconnecting MQTT client cleanly")
        try:
            client_iot.disconnect()
            client_iot.loop_stop()
        except Exception as e:
            logger.warning(f"Error during clean disconnect: {e}")
        logger.info("Shutdown complete")
 

#Running
main()

