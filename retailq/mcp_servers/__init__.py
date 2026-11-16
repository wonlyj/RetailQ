"""Independent mock business systems using the official MCP Python SDK."""
import argparse


def server_arguments(default_port,argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',choices=('127.0.0.1','localhost','::1'),default='127.0.0.1')
    parser.add_argument('--port',type=int,default=default_port)
    args=parser.parse_args(argv)
    if not 1<=args.port<=65535:parser.error('port must be between 1 and 65535')
    return args
