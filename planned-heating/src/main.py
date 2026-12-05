from argparse import ArgumentParser, ArgumentTypeError
import asyncio
from datetime import time
import services.activity
import services.core
import services.filewatcher
import services.timer
import services.uistatus
import services.web
import adapter.tado
import logging, logging.handlers
from models.settings import CoreSettings
import os
import sys, time


DEFAULT_DATA_DIR = os.path.normpath("./.cache")

def valid_port(value: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ArgumentTypeError(f"Port must be an integer: {value}")
    if port < 1 or port > 65535:
        raise ArgumentTypeError(f"Port out of range: {value}")
    return port

def valid_path(value: str | None) -> str:
    # If user did not provide the argument (argparse still calls type with the value),
    # treat empty or None as "use the default".
    if value in (None, ""):
        return DEFAULT_DATA_DIR

    # Normalize to handle things like "./dir"
    norm = os.path.normpath(value)

    # Reject absolute paths
    #if os.path.isabs(norm):
    #    raise ArgumentTypeError("Path must be relative, not absolute.")

    # Must exist and be a directory
    if not os.path.isdir(norm):
        raise ArgumentTypeError(f"Relative path does not exist or is not a directory: {value}")

    return norm

def create_file_log_handler(log_file: str = None) -> logging.Handler:
    """Configures a daily rotating file logging handler with the given file name.

    Args:
        log_file (str, optional): The name of the log file. Defaults to None.

    Returns:
        logging.Handler: A configured logging handler.
    """
    return configure_log_handler(
        logging.handlers.TimedRotatingFileHandler(log_file, when='d', backupCount=7, encoding='utf-8'))

def create_console_log_handler() -> logging.Handler:
    """Configures a console logging handler.

    Returns:
        logging.Handler: A configured logging handler.
    """
    return configure_log_handler(
        logging.StreamHandler()) # log to stderr

def configure_log_handler(log_handler: logging.Handler) -> logging.Handler:
    """Sets a logging Formatter for the given logging handler.

    Args:
        log_handler (logging.Handler): A logging handler which should be configured with a formatter.

    Returns:
        logging.Handler: A configured logging handler.
    """
    formatter = logging.Formatter(fmt='%(asctime)s %(name)s %(levelname)s - %(message)s', datefmt='%b %d %H:%M:%S')
    log_handler.setFormatter(formatter)

    return log_handler


async def main(argv):

    logging_argparse = ArgumentParser(prog=__file__, add_help=False)
    logging_argparse.add_argument('--log-level', default='INFO', help='set log level')
    logging_argparse.add_argument('-l', '--log-file', help='set log file')
    logging_args, _ = logging_argparse.parse_known_args(argv)

    try:
        log_level = logging_args.log_level
    except ValueError:
        logging.error("Invalid log level: {}".format(logging_args.log_level))
        sys.exit(1)

    log_file = logging_args.log_file

    if log_file:
        logging.basicConfig(handlers = [ create_file_log_handler(log_file),
                                         create_console_log_handler() ],
                            level = log_level)
    else:
        logging.basicConfig(handlers = [ create_console_log_handler() ], level = log_level)

    logger = logging.getLogger(__name__)
    logger.info('Starting')
    logger.info("Log level set: {}".format(logging.getLevelName(logger.getEffectiveLevel())))

    parsers = [logging_argparse]
    main_parser = ArgumentParser(prog=__file__, parents=parsers)
    main_parser.add_argument('-c', '--config-file')
    main_parser.add_argument('-d', '--data-dir', type=valid_path, default=None,  # type() handles the default substitution
        help="Relative path to the data directory (defaults to ./.data)."
    )
    main_parser.add_argument('--web-port', type=valid_port, default=8000,
        help="Port for the web UI (defaults to 8000)."
    )
    main_args = main_parser.parse_args(argv)

    config_file = main_args.config_file
    data_dir = main_args.data_dir

    logger.info("Config file is: {}".format(config_file))
    logger.info("data directory is: {}".format(data_dir))

    try:
        # Create a queue that we will use to store our "workload".
        queue = asyncio.Queue()

        config = CoreSettings.load_from(config_file)
        polling_minutes = config.polling_minutes

        tado = adapter.tado.TadoAdapter(data_dir=data_dir)
        activity = services.activity.Activity()
        status_store = services.uistatus.UiStatusStore(data_dir)

        async with asyncio.TaskGroup() as tg:
            # Save a reference to the result of this function, otherwise it may get
            # garbage collected at any time, even before it’s done
            core_task = tg.create_task(
                services.core.Service(config_file, queue, tado, data_dir, activity, status_store)
                .run())

            timer_task = tg.create_task(
                services.timer.Service(polling_minutes, queue, config.full_update_on_first_run)
                .run())

            config_file_changes_task = tg.create_task(
                services.filewatcher.Service(config_file, queue)
                .run())

            web_task = tg.create_task(
                services.web.Service(queue, activity, status_store, config_file, data_dir, main_args.web_port)
                .run())

            logger.info("Started at %s", time.strftime('%X'))

            # queue.put_nowait(services.core.Message())

    except asyncio.CancelledError:
        logger.info("Exited at %s", time.strftime('%X'))

    except Exception as e:
        logger.critical(e)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
