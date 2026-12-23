# -*- coding:utf-8 -*-

from setuptools import setup


setup(
    name='cstug-to-dmlcz',
    version='0.0.2',
    author='Vít Novotný',
    author_email='witiko@mail.muni.cz',
    license_expression="GPL-3.0-or-later",
    description='Converts CSTUG XML to DML-CZ XML',
    packages=['cstug_to_dmlcz'],
    package_dir={'cstug_to_dmlcz': 'cstug_to_dmlcz'},
    entry_points={
        'console_scripts': [
            'cstug-to-dmlcz=cstug_to_dmlcz.cstug_to_dmlcz:main',
        ],
    },
    setup_requires=[
        'setuptools',
    ],
    install_requires=[
        'lxml>=4.9.4,<7',
        'click~=7.1.2',
        'pypdf>=6.0,<7',
        'pycountry~=20.7.3',
        'requests~=2.26.0',
    ],
    classifiers=[
        'Development Status :: 3 - Alpha',
        'Environment :: Console',
        'Intended Audience :: Developers',
        'Operating System :: OS Independent',
        'Programming Language :: Python',
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.9',
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
        'Topic :: Text Processing :: Markup :: XML',
        'Topic :: Utilities',
    ],
    python_requires='>=3.9',
    zip_safe=True,
)
